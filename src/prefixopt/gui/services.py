"""
Service layer for the GUI.

Each ``run_*`` function performs one complete operation: it loads inputs from
either a file path or raw text, calls the core algorithms, and returns a result
dataclass (see ``models.py``) containing a ready-to-display ``formatted_text``.
Functions are executed off the GUI thread by ``ComparisonThread`` so the UI stays
responsive. This module is the GUI equivalent of the CLI command modules but
returns structured objects instead of printing to stdout.

Key entry points: run_optimize, run_add, run_filter, run_merge, run_exclude,
run_self_intersect, run_stats, run_check. List Split lives in list_processing;
multi-source Intersect lives in comparison. CLI/API Diff live outside the GUI.
"""


import io
import ipaddress
from pathlib import Path
from typing import (
    Iterable,
    Iterator,
    List,
    Optional,
    Tuple,
    Union,
)

from ..comments import (
    CommentIndex,
    apply_append_comment,
    merge_comments,
    normalize_comment,
)
from ..core.ip_counter import (
    get_duplicate_prefixes,
    get_prefix_statistics,
)
from ..core.ip_utils import IPNet, is_subnet_of, normalize_prefix
from ..core.operations.aggregator import aggregate as aggregate_networks
from ..core.operations.coverage import cancellation_scope
from ..core.operations.filter import filter_special
from ..core.operations.sorter import sort_networks
from ..core.operations.subtractor import subtract_networks
from ..core.pipeline import process_prefixes
from ..data.file_reader import (
    read_networks,
    read_prefixes_with_comments,
    read_stream,
    read_stream_with_comments,
)
from .merge_audit import MergeAuditBuilder
from .models import (
    CheckResult,
    ExcludeResult,
    FilterResult,
    MergeResult,
    OptimizeResult,
    SelfOverlapResult,
    StatsResult,
)
from .output_formatter import format_prefixes, format_statistics

InputSource = Union[Path, str]


def _load_networks(
    source: InputSource,
    strict: bool = False,
    cancelled=None,
) -> Iterator[IPNet]:
    """Load networks from a file path or raw text, yielding IPNet objects."""
    with cancellation_scope(cancelled):
        if isinstance(source, Path):
            yield from read_networks(source, show_progress=False, strict=strict)
        else:
            yield from read_stream(io.StringIO(source), strict=strict)


def _load_with_comments(
    source: InputSource,
    strict: bool = False,
    cancelled=None,
) -> Iterator[Tuple[IPNet, str]]:
    """Use the same physical-line/comment grammar for pasted text and files."""
    with cancellation_scope(cancelled):
        if isinstance(source, Path):
            yield from read_prefixes_with_comments(source, strict=strict)
        else:
            yield from read_stream_with_comments(io.StringIO(source), strict=strict)


def _deduplicate_commented(
    source: Iterable[Tuple[IPNet, str]],
    ipv4_only: bool = False,
    ipv6_only: bool = False,
) -> List[Tuple[IPNet, str]]:
    """Deduplicate networks preserving a non-empty comment, then sort broadest-first."""
    unique_map: dict[IPNet, str] = {}

    for net, comment in source:
        if ipv4_only and net.version != 4:
            continue
        if ipv6_only and net.version != 6:
            continue

        if net not in unique_map:
            unique_map[net] = comment
        elif not unique_map[net] and comment:
            unique_map[net] = comment

    result = list(unique_map.items())
    del unique_map

    result.sort(
        key=lambda x: (
            x[0].version,
            int(x[0].network_address),
            x[0].prefixlen,
        )
    )
    return result


def run_optimize(
    source: InputSource,
    fmt: str,
    ipv4_only: bool = False,
    ipv6_only: bool = False,
    keep_comments: bool = False,
    append_comment: Optional[str] = None,
    keep_existing_comments: bool = False,
    strict: bool = False,
) -> OptimizeResult:
    """Optimize a source (sort, remove nested, aggregate). In comment/append mode aggregation is disabled so comments remain meaningful."""
    if append_comment and not keep_existing_comments:
        raw_list = list(_load_networks(source, strict=strict))
        input_count = len(raw_list)
        result_list = list(
            process_prefixes(
                raw_list,
                sort=True,
                remove_nested=True,
                aggregate=True,
                ipv4_only=ipv4_only,
                ipv6_only=ipv6_only,
            )
        )
        commented = [(net, normalize_comment(append_comment)) for net in result_list]
        return OptimizeResult(
            keep_comments=True,
            prefixes=result_list,
            input_count=input_count,
            output_count=len(result_list),
            commented_prefixes=commented,
            formatted_text=format_prefixes([], fmt, commented=commented),
        )

    if keep_comments or keep_existing_comments or append_comment:
        input_count = 0

        def counted_rows():
            nonlocal input_count
            for net, comment in _load_with_comments(source, strict=strict):
                input_count += 1
                yield net, comment

        raw = counted_rows()
        if append_comment:
            raw = (
                (net, apply_append_comment(comment, append_comment, True))
                for net, comment in raw
            )
        commented = _deduplicate_commented(
            raw, ipv4_only=ipv4_only, ipv6_only=ipv6_only
        )
        formatted_text = format_prefixes([], fmt, commented=commented)

        return OptimizeResult(
            keep_comments=True,
            input_count=input_count,
            output_count=len(commented),
            commented_prefixes=commented,
            formatted_text=formatted_text,
        )

    raw_list = list(_load_networks(source, strict=strict))
    input_count = len(raw_list)

    result_iter = process_prefixes(
        raw_list,
        sort=True,
        remove_nested=True,
        aggregate=True,
        ipv4_only=ipv4_only,
        ipv6_only=ipv6_only,
    )
    result_list = list(result_iter)
    formatted_text = format_prefixes(result_list, fmt)

    return OptimizeResult(
        keep_comments=False,
        prefixes=result_list,
        input_count=input_count,
        output_count=len(result_list),
        formatted_text=formatted_text,
    )


def run_add(
    source: InputSource,
    new_prefix: str,
    fmt: str,
    keep_comments: bool = False,
    append_comment: Optional[str] = None,
    keep_existing_comments: bool = False,
    strict: bool = False,
) -> OptimizeResult:
    """Add one prefix to a source and re-optimize or merge it into the commented list."""
    net_to_add = normalize_prefix(new_prefix, strict=strict)

    if append_comment and not keep_existing_comments:
        data = list(_load_networks(source, strict=strict))
        input_count = len(data)
        if net_to_add not in data:
            data.append(net_to_add)
        result = list(
            process_prefixes(data, sort=True, remove_nested=True, aggregate=True)
        )
        commented = [(net, normalize_comment(append_comment)) for net in result]
        formatted_text = format_prefixes([], fmt, commented=commented)
        return OptimizeResult(
            keep_comments=True,
            input_count=input_count + 1,
            output_count=len(result),
            commented_prefixes=commented,
            formatted_text=formatted_text,
        )

    if keep_comments or append_comment:
        raw = _load_with_comments(source, strict=strict)
        commented_map = dict(_deduplicate_commented(raw))
        if append_comment:
            for key, comment in commented_map.items():
                commented_map[key] = apply_append_comment(
                    comment, append_comment, keep_existing_comments
                )
        new_key = net_to_add
        if new_key not in commented_map:
            commented_map[new_key] = normalize_comment(append_comment) if append_comment else f"# Added manually: {new_prefix}"
        elif append_comment:
            commented_map[new_key] = apply_append_comment(
                commented_map[new_key], append_comment, keep_existing_comments
            )
        commented = sorted(
            commented_map.items(),
            key=lambda row: (row[0].version, int(row[0].network_address), row[0].prefixlen),
        )
        del commented_map
        formatted_text = format_prefixes([], fmt, commented=commented)

        return OptimizeResult(
            keep_comments=True,
            input_count=len(commented),
            output_count=len(commented),
            commented_prefixes=commented,
            formatted_text=formatted_text,
        )

    data = list(_load_networks(source, strict=strict))
    input_count = len(data)

    if net_to_add not in data:
        data.append(net_to_add)

    result = list(
        process_prefixes(
            data, sort=True, remove_nested=True, aggregate=True
        )
    )
    formatted_text = format_prefixes(result, fmt)

    return OptimizeResult(
        keep_comments=False,
        input_count=input_count + 1,
        output_count=len(result),
        formatted_text=formatted_text,
    )


def run_filter(
    source: InputSource,
    fmt: str,
    exclude_private: bool = False,
    exclude_loopback: bool = False,
    exclude_link_local: bool = False,
    exclude_multicast: bool = False,
    exclude_reserved: bool = False,
    bogons: bool = False,
    keep_comments: bool = False,
    append_comment: Optional[str] = None,
    keep_existing_comments: bool = False,
    strict: bool = False,
) -> FilterResult:
    """Filter special-use networks out of a source. In comment mode each surviving prefix keeps/gets a comment."""
    flags = dict(
        exclude_private=exclude_private or bogons,
        exclude_loopback=exclude_loopback or bogons,
        exclude_link_local=exclude_link_local or bogons,
        exclude_multicast=exclude_multicast or bogons,
        exclude_reserved=exclude_reserved or bogons,
        exclude_unspecified=True,
    )

    original_count = 0
    remaining_count = 0

    def counted_networks():
        nonlocal original_count
        for net in _load_networks(source, strict=strict):
            original_count += 1
            yield net

    def kept_networks():
        nonlocal remaining_count
        for net in filter_special(counted_networks(), **flags):
            remaining_count += 1
            yield net

    def kept_comments():
        nonlocal original_count, remaining_count
        for net, comment in _load_with_comments(source, strict=strict):
            original_count += 1
            if not next(filter_special((net,), **flags), None):
                continue
            if append_comment:
                comment = apply_append_comment(
                    comment if keep_existing_comments else "",
                    append_comment,
                    keep_existing_comments,
                )
            remaining_count += 1
            yield net, comment

    # Filter is a row operation: neither sorting nor a structured result
    # requires retaining every parsed input/survivor until formatting finishes.
    if keep_comments or append_comment:
        formatted_text = format_prefixes([], fmt, commented=kept_comments())
    else:
        formatted_text = format_prefixes(kept_networks(), fmt)
    return FilterResult(
        original_count=original_count,
        removed_count=original_count - remaining_count,
        formatted_text=formatted_text,
    )


def run_merge(
    source1: InputSource,
    source2: InputSource,
    fmt: str,
    keep_comments: bool = False,
    append_comment: Optional[str] = None,
    keep_existing_comments: bool = False,
    strict: bool = False,
) -> MergeResult:
    """Merge two sources. In comment mode Source 2 comments are preserved; Source 1 may get an append-comment."""
    audit = MergeAuditBuilder(keep_comments)
    if keep_comments:
        unique_map: dict[str, str] = {}
        annotation = normalize_comment(append_comment)

        # Source 2 = existing (old/base) list.
        for ip, comment in audit.read(source2, 2, strict=strict):
            ip_str = str(ip)
            if ip_str not in unique_map or (not unique_map[ip_str] and comment):
                unique_map[ip_str] = comment

        # Source 1 = incoming (new) list. Marker is applied to every Source 1
        # prefix, including duplicates already present in Source 2.
        for ip, comment in audit.read(source1, 1, strict=strict):
            ip_str = str(ip)

            if annotation:
                source1_comment = (
                    comment if keep_existing_comments else ""
                )
                combined = merge_comments(source1_comment, annotation)
            else:
                combined = comment

            if ip_str in unique_map:
                if annotation and not keep_existing_comments:
                    unique_map[ip_str] = combined
                else:
                    unique_map[ip_str] = merge_comments(
                        unique_map[ip_str], combined
                    )
            else:
                unique_map[ip_str] = combined

        review = audit.finish()
        commented: List[Tuple[IPNet, str]] = []
        for ip_str, comm in unique_map.items():
            net = ipaddress.ip_network(ip_str, strict=False)
            commented.append((net, comm))
        del unique_map

        commented.sort(
            key=lambda x: (
                x[0].version,
                int(x[0].network_address),
                x[0].prefixlen,
            )
        )

        formatted_text = format_prefixes([], fmt, commented=commented)

        return MergeResult(
            keep_comments=True,
            total_count=len(commented),
            commented_prefixes=commented,
            formatted_text=formatted_text,
            audit=review,
        )

    # Read OLD first so duplicate provenance points back to the base list.
    def merged_rows():
        for source, number in ((source2, 2), (source1, 1)):
            for net, _ in audit.read(source, number, strict=strict):
                yield net
    # The same pipeline stages, separated only to report their individual
    # reductions. Keep-comments never enters either of these stages.
    unnested = list(process_prefixes(
        merged_rows(), sort=True, remove_nested=True, aggregate=False,
    ))
    result = aggregate_networks(unnested)
    review = audit.finish(
        nested_removed=audit.unique_prefix_count - len(unnested),
        aggregation_reduction=len(unnested) - len(result),
    )
    del unnested
    formatted_text = format_prefixes(result, fmt)

    return MergeResult(
        keep_comments=False,
        total_count=len(result),
        formatted_text=formatted_text,
        audit=review,
    )


def run_self_intersect(
    source: InputSource,
    strict: bool = False,
    name: str = "Source A",
    cancelled=None,
) -> SelfOverlapResult:
    """Count internal overlaps exactly; bound only the displayed pair preview.

    Two or more sources use comparison.run_coverage, not this self-check.
    Duplicate rows count as distinct occurrences. Participant output is full.
    """
    from ..core.operations.self_overlap import summarize_self_overlaps

    with cancellation_scope(cancelled):
        pairs, count, participants, _ = summarize_self_overlaps(
            _load_networks(source, strict=strict), cancelled=cancelled
        )
        return SelfOverlapResult(
            pairs=[(child, parent) for parent, child in pairs],
            prefixes=sort_networks(participants),
            overlap_count=count,
            name=name,
        )


def run_exclude(
    source: InputSource,
    target: InputSource,
    fmt: str,
    keep_comments: bool = False,
    append_comment: Optional[str] = None,
    keep_existing_comments: bool = False,
    ipv4_only: bool = False,
    ipv6_only: bool = False,
    strict: bool = False,
    cancelled=None,
    single_target=False,
) -> ExcludeResult:
    """Subtract target from source (hole punching), optionally inheriting/annotating comments."""
    from ..core.operations.coverage import check_cancelled
    from ..data.exclusion_reader import read_exclusions

    if ipv4_only and ipv6_only:
        raise ValueError("Choose IPv4 only OR IPv6 only, not both")
    check_cancelled(cancelled)
    exclude_list = ([normalize_prefix(target, strict=strict)] if single_target
                    else read_exclusions(target, strict=strict, cancelled=cancelled))

    def checked(rows):
        for index, row in enumerate(rows):
            if index % 512 == 0:
                check_cancelled(cancelled)
            yield row
        check_cancelled(cancelled)

    if append_comment and not keep_existing_comments:
        source_list = checked(_load_networks(source, strict=strict, cancelled=cancelled))
        raw_result = subtract_networks(source_list, exclude_list, cancelled=cancelled)
        del source_list, exclude_list
        result = list(
            process_prefixes(
                raw_result,
                sort=True,
                remove_nested=True,
                aggregate=True,
                ipv4_only=ipv4_only,
                ipv6_only=ipv6_only,
            )
        )
        commented = [(net, normalize_comment(append_comment)) for net in result]
        return ExcludeResult(
            keep_comments=True,
            total_count=len(commented),
            commented_prefixes=commented,
            formatted_text=format_prefixes([], fmt, commented=commented),
        )

    if keep_comments or append_comment:
        source_prefixes: List[IPNet] = []
        comments_map: dict[IPNet, str] = {}

        for net, comm in checked(_load_with_comments(source, strict=strict, cancelled=cancelled)):
            if (ipv4_only and net.version != 4) or (ipv6_only and net.version != 6):
                continue
            source_prefixes.append(net)
            if comm:
                comments_map[net] = merge_comments(comments_map.get(net, ""), comm)

        raw_result = subtract_networks(source_prefixes, exclude_list, cancelled=cancelled)
        del source_prefixes, exclude_list
        raw_result.sort(
            key=lambda x: (x.version, int(x.network_address), x.prefixlen)
        )

        comment_index = CommentIndex(comments_map)
        commented: List[Tuple[IPNet, str]] = []
        for fragment in checked(raw_result):
            inherited = comment_index.get(fragment)
            if append_comment:
                inherited = apply_append_comment(
                    inherited, append_comment, keep_existing_comments
                )
            commented.append((fragment, inherited))

        formatted_text = format_prefixes([], fmt, commented=commented)

        return ExcludeResult(
            keep_comments=True,
            total_count=len(commented),
            commented_prefixes=commented,
            formatted_text=formatted_text,
        )

    source_list = checked(_load_networks(source, strict=strict, cancelled=cancelled))
    raw_result = subtract_networks(source_list, exclude_list, cancelled=cancelled)
    del source_list, exclude_list

    result = list(
        process_prefixes(
            raw_result,
            sort=True,
            remove_nested=True,
            aggregate=True,
            ipv4_only=ipv4_only,
            ipv6_only=ipv6_only,
        )
    )
    formatted_text = format_prefixes(result, fmt)

    return ExcludeResult(
        keep_comments=False,
        total_count=len(result),
        formatted_text=formatted_text,
    )


def run_stats(source: InputSource, strict: bool = False) -> StatsResult:
    """Return summary statistics for a source list."""
    data = list(_load_networks(source, strict=strict))
    raw_stats = get_prefix_statistics(data)

    ipv4_count = sum(p.version == 4 for p in data)
    ipv6_count = len(data) - ipv4_count

    duplicates = get_duplicate_prefixes(data)

    result = StatsResult(
        original_prefix_count=raw_stats["original_prefix_count"],
        optimized_prefix_count=raw_stats["optimized_prefix_count"],
        compression_ratio_percent=raw_stats["compression_ratio_percent"],
        original_total_ips=raw_stats["original_total_ips"],
        unique_ips=raw_stats["unique_ips"],
        addresses_saved=raw_stats["addresses_saved"],
        ipv4_count=ipv4_count,
        ipv6_count=ipv6_count,
        duplicates=[(str(p), c) for p, c in duplicates],
    )

    result.formatted_text = format_statistics(result)
    return result


def run_check(
    target: str,
    source: InputSource,
    strict: bool = False,
) -> CheckResult:
    """Return all networks in source that contain the target IP/prefix."""
    try:
        if "/" in target:
            check_item = ipaddress.ip_network(target, strict=False)
        else:
            check_item = ipaddress.ip_address(target)
    except ValueError:
        return CheckResult(target=target, found=False)

    containing: List[IPNet] = []

    for net in _load_networks(source, strict=strict):
        if net.version != check_item.version:
            continue

        if isinstance(
            check_item, (ipaddress.IPv4Address, ipaddress.IPv6Address)
        ):
            if check_item in net:
                containing.append(net)
        else:
            if is_subnet_of(check_item, net):
                containing.append(net)

    formatted_text = format_prefixes(containing, "list") if containing else ""

    return CheckResult(
        target=target,
        found=len(containing) > 0,
        containing_networks=containing,
        formatted_text=formatted_text,
    )
