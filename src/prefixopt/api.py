"""Thin public Python facade over application operations, never over Qt.

Function names and list/dictionary return shapes are retained. Operation
semantics now follow GUI contracts: Merge comments combine OLD then NEW,
Intersect is exact common address space, Split never widens a narrower prefix.
See docs/application-refactor/CONTRACTS_RU.md for intentional compatibility changes.
"""
from typing import Dict, Iterator, List, Tuple, Union

from .core.ip_utils import IPNet
from .application import operations as ops
from .application.sources import InputSource as InputSource, load_networks


def load(source: InputSource) -> Iterator[IPNet]:
    yield from load_networks(source)


def optimize(source: InputSource, ipv4_only: bool = False, ipv6_only: bool = False,
             remove_nested: bool = True, aggregate: bool = True, bogons: bool = False,
             keep_comments: bool = False) -> Union[List[IPNet], List[Tuple[IPNet, str]]]:
    return list(ops.optimize(source, ipv4_only, ipv6_only, keep_comments,
                             remove_nested=remove_nested, aggregate=aggregate, bogons=bogons).rows)


def add(source: InputSource, new_prefix: str, keep_comments: bool = False) -> Union[List[IPNet], List[Tuple[IPNet, str]]]:
    return list(ops.add(source, new_prefix, keep_comments).rows)


def filter(source: InputSource, exclude_private: bool = False, bogons: bool = False) -> List[IPNet]:
    return list(ops.filter_rows(source, exclude_private=exclude_private, bogons=bogons).networks())


def merge(*sources: InputSource, keep_comments: bool = False) -> Union[List[IPNet], List[Tuple[IPNet, str]]]:
    return list(ops.merge(sources, keep_comments).rows)


def intersect(source_a: InputSource, source_b: InputSource) -> List[IPNet]:
    report, rows = ops.intersect((source_a, source_b))
    try:
        return [row.network for row in rows]
    finally:
        report.store.close()


def split(target: str, length: int) -> List[IPNet]:
    return list(ops.split_prefix(target, length).rows)


def exclude(source: InputSource, target: InputSource) -> List[IPNet]:
    return list(ops.exclude(source, target).rows)


def diff(new_source: InputSource, old_source: InputSource) -> Tuple[List[IPNet], List[IPNet], List[IPNet]]:
    return ops.diff(new_source, old_source)


def stats(source: InputSource) -> Dict[str, Union[int, float]]:
    result = ops.stats(source, details=False)
    return {name: getattr(result, name) for name in ops.STATISTIC_FIELDS}


def check(target: str, source: InputSource) -> List[IPNet]:
    return ops.check(target, source).containing_networks
