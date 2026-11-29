"""Exact bounded-memory self-overlap summary, including duplicate rows.

CIDR intervals are laminar: distinct overlapping networks form an ancestor
chain of at most 129 entries. Multiplicity is counted, not expanded into pairs.
"""
from collections import Counter

from ..ip_utils import network_end
from .coverage import ComparisonCancelled


def summarize_self_overlaps(networks, preview_limit=500, cancelled=None):
    counts = Counter()
    for index, net in enumerate(networks):
        if index % 512 == 0 and cancelled and cancelled():
            raise ComparisonCancelled()
        counts[net] += 1
    ordered = sorted(counts, key=lambda n: (n.version, int(n.network_address), n.prefixlen))
    stack = []
    pairs = []
    total = 0
    participants = set()
    shared = set()

    def record(parent, child, multiplicity):
        nonlocal total
        total += multiplicity
        participants.update((parent, child))
        shared.add(child)
        remaining = max(0, preview_limit - len(pairs))
        if remaining:
            pairs.extend([(parent, child)] * min(remaining, multiplicity))

    for index, net in enumerate(ordered):
        if index % 256 == 0 and cancelled and cancelled():
            raise ComparisonCancelled()
        while stack and (stack[-1].version != net.version or
                         network_end(stack[-1]) < int(net.network_address)):
            stack.pop()
        count = counts[net]
        if count > 1:
            record(net, net, count * (count - 1) // 2)
        for parent in stack:
            record(parent, net, counts[parent] * count)
        stack.append(net)
    return pairs, total, participants, shared
