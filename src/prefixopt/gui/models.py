"""
Dataclasses used to ferry operation results from background workers to the GUI.

Each service function in :mod:`prefixopt.gui.services` returns one of these
objects. Tabs connect to the worker's ``result`` signal and read both the
ready-to-display ``formatted_text`` and the structured fields used to update
status counters. Keeping result types explicit makes the signal/slot boundary
type-friendly and easy to test.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from ..core.ip_utils import IPNet
from .merge_audit import MergeAudit


@dataclass
class OptimizeResult:
    """Result of an optimize/add run."""

    prefixes: List[IPNet] = field(default_factory=list)
    # Populated when the operation ran in comment-preserving mode.
    commented_prefixes: List[Tuple[IPNet, str]] = field(default_factory=list)
    keep_comments: bool = False
    input_count: int = 0
    output_count: int = 0
    # Final text shown in the output panel.
    formatted_text: str = ""


@dataclass
class FilterResult:
    """Result of a filter run."""

    prefixes: List[IPNet] = field(default_factory=list)
    original_count: int = 0
    removed_count: int = 0
    formatted_text: str = ""


@dataclass
class MergeResult:
    """Result of a merge run."""

    prefixes: List[IPNet] = field(default_factory=list)
    commented_prefixes: List[Tuple[IPNet, str]] = field(default_factory=list)
    keep_comments: bool = False
    total_count: int = 0
    formatted_text: str = ""

    audit: Optional[MergeAudit] = None


@dataclass
class SelfOverlapResult:
    """Bounded pair preview and complete participants for one-source Intersect."""

    pairs: List[Tuple[IPNet, IPNet]] = field(default_factory=list)  # subnet, parent
    prefixes: List[IPNet] = field(default_factory=list)
    overlap_count: int = 0
    name: str = ""
    formatted_text: str = ""


@dataclass
class ExcludeResult:
    """Result of a subtract/exclude operation."""

    prefixes: List[IPNet] = field(default_factory=list)
    commented_prefixes: List[Tuple[IPNet, str]] = field(default_factory=list)
    keep_comments: bool = False
    total_count: int = 0
    formatted_text: str = ""


@dataclass
class StatsResult:
    """Statistics shown in the stats tab."""

    original_prefix_count: int = 0
    optimized_prefix_count: int = 0
    compression_ratio_percent: float = 0.0
    original_total_ips: int = 0
    unique_ips: int = 0
    addresses_saved: int = 0
    ipv4_count: int = 0
    ipv6_count: int = 0
    duplicates: List[Tuple[str, int]] = field(default_factory=list)

    formatted_text: str = ""
    duplicate_count: Optional[int] = None

    def __post_init__(self):
        if self.duplicate_count is None:
            self.duplicate_count = len(self.duplicates)


@dataclass
class CheckResult:
    """Result of looking up a target IP/prefix in a list."""

    target: str = ""
    found: bool = False
    containing_networks: List[IPNet] = field(default_factory=list)
    formatted_text: str = ""

    containing_count: Optional[int] = None

    def __post_init__(self):
        if self.containing_count is None:
            self.containing_count = len(self.containing_networks)
