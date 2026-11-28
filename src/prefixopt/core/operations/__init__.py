"""
Individual prefix-list operations.

Each module exposes one pure algorithm operating on :data:`IPNet` objects.
They are composed by :mod:`core.pipeline` and by the CLI/GUI service layer.
"""

from .aggregator import aggregate
from .diff import calculate_diff
from .filter import filter_special
from .nested import remove_nested
from .overlap import find_self_overlaps, find_two_list_overlaps
from .sorter import sort_networks
from .subnetter import split_network
from .subtractor import subtract_networks

__all__ = ["aggregate", "remove_nested", "sort_networks", "filter_special",
           "split_network", "calculate_diff", "subtract_networks",
           "find_two_list_overlaps", "find_self_overlaps"]
