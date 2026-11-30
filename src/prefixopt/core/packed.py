"""Compact, re-iterable internal network storage.

Public API wrappers still return lists of stdlib networks. Global pipeline
stages own integer buffers and never mutate the caller's networks or lists.
IPv4 and IPv6 keys have the same ordering as (version, address, prefixlen).
"""
from array import array
from collections.abc import Sequence
from ipaddress import IPv4Network, IPv6Network

from .operations.coverage import check_cancelled

_V6 = 1 << 136


def network_key(net):
    return (0 if net.version == 4 else _V6) | (int(net.network_address) << 8) | net.prefixlen


def key_network(key):
    cls = IPv6Network if key & _V6 else IPv4Network
    return cls(((key & (_V6 - 1)) >> 8, key & 255))


class PackedNetworks(Sequence):
    """Value sequence, decoding only requested objects; safe to pickle for IPC."""
    def __init__(self, keys=()):
        self._v4 = array('Q')
        self._v6 = bytearray()
        for i, key in enumerate(keys):
            if i % 1024 == 0:
                check_cancelled()
            if key & _V6:
                self._v6.extend((key ^ _V6).to_bytes(17, 'big'))
            else:
                self._v4.append(key)

    def __len__(self):
        return len(self._v4) + len(self._v6) // 17

    def keys(self):
        yield from self._v4
        for offset in range(0, len(self._v6), 17):
            yield _V6 | int.from_bytes(self._v6[offset:offset + 17], 'big')

    def __iter__(self):
        for i, key in enumerate(self.keys()):
            if i % 1024 == 0:
                check_cancelled()
            yield key_network(key)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        if index < len(self._v4):
            return key_network(self._v4[index])
        offset = (index - len(self._v4)) * 17
        return key_network(_V6 | int.from_bytes(self._v6[offset:offset + 17], 'big'))

    def clear(self):
        del self._v4[:]
        self._v6.clear()

    def __eq__(self, other):
        if not isinstance(other, Sequence):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a, b in zip(self, other))


def sorted_keys(networks):
    if isinstance(networks, PackedNetworks):
        rows = list(networks.keys())
    else:
        rows = []
        for i, net in enumerate(networks):
            if i % 1024 == 0:
                check_cancelled()
            rows.append(network_key(net))
    check_cancelled()
    rows.sort()
    check_cancelled()
    return rows


def process_packed(networks, remove_nested=True, aggregate=True):
    """Sort and optionally compact/aggregate, with independent flag semantics.

    In particular aggregate=True does NOT implicitly remove duplicates or
    nested input when remove_nested=False (the established pipeline contract).
    """
    return _process_sorted(sorted_keys(networks), remove_nested, aggregate)


def process_keys(keys, remove_nested=True, aggregate=True):
    """Internal canonical-key entry, avoiding a decode/re-encode round trip."""
    rows = []
    for i, key in enumerate(keys):
        if i % 1024 == 0:
            check_cancelled()
        rows.append(key)
    rows.sort()
    check_cancelled()
    return _process_sorted(rows, remove_nested, aggregate)


def key_size(key):
    return 1 << ((128 if key & _V6 else 32) - (key & 255))


def _process_sorted(rows, remove_nested, aggregate):
    if remove_nested:
        write = 0
        parent_family, parent_end = None, -1
        for i, row in enumerate(rows):
            if i % 1024 == 0:
                check_cancelled()
            family = bool(row & _V6)
            start = (row & (_V6 - 1)) >> 8
            if family == parent_family and start <= parent_end:
                continue
            rows[write] = row
            write += 1
            parent_family = family
            parent_end = start + (1 << ((128 if family else 32) - (row & 255))) - 1
        del rows[write:]
    if aggregate:
        write = 0
        for i, row in enumerate(rows):
            if i % 1024 == 0:
                check_cancelled()
            rows[write] = row
            write += 1
            while write >= 2:
                left, right = rows[write - 2], rows[write - 1]
                prefix = left & 255
                family = bool(left & _V6)
                if family != bool(right & _V6) or prefix != (right & 255) or prefix == 0:
                    break
                start = (left & (_V6 - 1)) >> 8
                other = (right & (_V6 - 1)) >> 8
                size = 1 << ((128 if family else 32) - prefix)
                if start + size != other or start % (size * 2):
                    break
                rows[write - 2] = left - 1
                write -= 1
        del rows[write:]
    result = PackedNetworks(rows)
    check_cancelled()
    return result


class PackedIntervals:
    """Normalized intervals without resident tuples or per-address Python ints."""
    def __init__(self):
        self._v4 = array('I')
        self._v6 = bytearray()

    def append(self, version, start, end):
        if version == 4:
            self._v4.extend((start, end))
        else:
            self._v6.extend(start.to_bytes(16, 'big'))
            self._v6.extend(end.to_bytes(16, 'big'))

    def __len__(self):
        return len(self._v4) // 2 + len(self._v6) // 32

    def __iter__(self):
        for i in range(0, len(self._v4), 2):
            yield 4, self._v4[i], self._v4[i + 1]
        for i in range(0, len(self._v6), 32):
            yield 6, int.from_bytes(self._v6[i:i + 16], 'big'), int.from_bytes(self._v6[i + 16:i + 32], 'big')


def packed_intervals(networks, cancelled=None):
    """Normalize one input, keeping only packed intervals between sources."""
    from .operations.coverage import cancellation_scope
    with cancellation_scope(cancelled):
        rows = sorted_keys(networks)
        result = PackedIntervals()
        pending = None
        for i, key in enumerate(rows):
            if i % 1024 == 0:
                check_cancelled()
            version = 6 if key & _V6 else 4
            start = (key & (_V6 - 1)) >> 8
            end = start + (1 << ((128 if version == 6 else 32) - (key & 255))) - 1
            if pending is not None and pending[0] == version and start <= pending[2] + 1:
                pending = (version, pending[1], max(pending[2], end))
            else:
                if pending is not None:
                    result.append(*pending)
                pending = (version, start, end)
        if pending is not None:
            result.append(*pending)
        check_cancelled()
        return result
