"""Canonical operations. GUI semantics, no UI imports and no output side effects.

PrefixOutput rows may be single-pass (Filter/Split). Adapters consume them once
through the common formatter or materialize only when their public API needs a
list. Counts for streaming Filter are final after complete consumption.
"""
import ipaddress
from dataclasses import dataclass, field
from typing import Iterable

from ..comments import CommentIndex, apply_append_comment, merge_comments, normalize_comment
from ..core.ip_counter import analyze_prefixes, get_prefix_statistics
from ..core.ip_utils import is_subnet_of, normalize_prefix
from ..core.operations.coverage import cancellation_scope, check_cancelled
from ..core.operations.diff import calculate_diff
from ..core.operations.filter import filter_special
from ..core.operations.self_overlap import summarize_self_overlaps
from ..core.operations.sorter import sort_networks
from ..core.operations.subtractor import subtract_networks
from ..core.packed import key_network, network_key, process_packed
from ..core.pipeline import process_prefixes
from ..core.validation import validate_families
from ..data.exclusion_reader import read_exclusions
from .merge_audit import MergeAuditBuilder
from .models import CheckResult, SelfOverlapResult, StatsResult
from .sources import TextSource, exclusion_source, iter_cancelled, load_comments, load_networks

MAX_SPLIT_OUTPUT = 500_000
OPERATIONS = ('optimize', 'split', 'optimize_split')
STATISTIC_FIELDS = ('original_prefix_count', 'optimized_prefix_count', 'compression_ratio_percent',
                    'original_total_ips', 'unique_ips', 'addresses_saved')


@dataclass
class PrefixOutput:
    rows: Iterable = field(default_factory=tuple)
    commented: bool = False
    input_count: int = 0
    output_count: int = 0
    audit: object = None

    def networks(self):
        return (row[0] for row in self.rows) if self.commented else iter(self.rows)


def validate_format(fmt, comments=False, comment_error='CSV format is not supported with comments'):
    if fmt not in ('list', 'csv'):
        raise ValueError('Unknown output format')
    if comments and fmt == 'csv':
        raise ValueError(comment_error)


def clean_annotation(value):
    """Normalize an annotation option exactly as the GUI input controls do."""
    return (value or '').strip() or None


def _comment_map(rows, ipv4_only=False, ipv6_only=False):
    validate_families(ipv4_only, ipv6_only)
    unique = {}
    for net, comment in rows:
        if (ipv4_only and net.version != 4) or (ipv6_only and net.version != 6):
            continue
        key = network_key(net)
        if key not in unique or (not unique[key] and comment):
            unique[key] = comment
    return unique


def _comment_rows(unique):
    for index, key in enumerate(sorted(unique)):
        if index % 1024 == 0:
            check_cancelled()
        yield key_network(key), unique[key]


def optimize(source, ipv4_only=False, ipv6_only=False, keep_comments=False,
             append_comment=None, keep_existing_comments=False, strict=False,
             *, remove_nested=True, aggregate=True, bogons=False):
    validate_families(ipv4_only, ipv6_only)
    result = PrefixOutput()

    def counted():
        for net in load_networks(source, strict):
            result.input_count += 1
            yield net

    if append_comment and not keep_existing_comments:
        networks = process_prefixes(counted(), ipv4_only=ipv4_only, ipv6_only=ipv6_only,
                                    remove_nested=remove_nested, aggregate=aggregate, bogons=bogons)
        annotation = normalize_comment(append_comment)
        result.rows = ((net, annotation) for net in networks)
        result.commented = True
        result.output_count = len(networks)
    elif keep_comments or keep_existing_comments or append_comment:
        def counted_rows():
            for net, comment in load_comments(source, strict):
                result.input_count += 1
                if bogons:
                    # Match the shared plain pipeline: reject/filter only the
                    # selected family, not a mixed range already excluded by
                    # ipv4_only/ipv6_only. Counts still include parsed inputs.
                    if (ipv4_only and net.version != 4) or (ipv6_only and net.version != 6):
                        continue
                    if next(filter_special((net,), exclude_private=True, exclude_loopback=True,
                                           exclude_link_local=True, exclude_multicast=True,
                                           exclude_reserved=True, exclude_unspecified=True), None) is None:
                        continue
                if append_comment:
                    comment = apply_append_comment(comment, append_comment, True)
                yield net, comment
        unique = _comment_map(counted_rows(), ipv4_only, ipv6_only)
        result.rows, result.commented = _comment_rows(unique), True
        result.output_count = len(unique)
    else:
        result.rows = process_prefixes(counted(), ipv4_only=ipv4_only, ipv6_only=ipv6_only,
                                       remove_nested=remove_nested, aggregate=aggregate, bogons=bogons)
        result.output_count = len(result.rows)
    return result


def add(source, new_prefix, keep_comments=False, append_comment=None,
        keep_existing_comments=False, strict=False):
    net_to_add = normalize_prefix(new_prefix, strict=strict)
    result = PrefixOutput(input_count=1)

    def with_added():
        for net in load_networks(source, strict):
            result.input_count += 1
            yield net
        yield net_to_add

    if append_comment and not keep_existing_comments:
        networks = process_prefixes(with_added())
        annotation = normalize_comment(append_comment)
        result.rows = ((net, annotation) for net in networks)
        result.commented, result.output_count = True, len(networks)
    elif keep_comments or append_comment:
        def counted_rows():
            for row in load_comments(source, strict):
                result.input_count += 1
                yield row
        unique = _comment_map(counted_rows())
        if append_comment:
            for key, comment in unique.items():
                unique[key] = apply_append_comment(comment, append_comment, keep_existing_comments)
        key = network_key(net_to_add)
        if key not in unique:
            unique[key] = normalize_comment(append_comment) if append_comment else f'# Added manually: {new_prefix}'
        elif append_comment:
            unique[key] = apply_append_comment(unique[key], append_comment, keep_existing_comments)
        result.rows, result.commented = _comment_rows(unique), True
        result.output_count = len(unique)
    else:
        result.rows = process_prefixes(with_added())
        result.output_count = len(result.rows)
    return result


def filter_rows(source, exclude_private=False, exclude_loopback=False, exclude_link_local=False,
                exclude_multicast=False, exclude_reserved=False, bogons=False, keep_comments=False,
                append_comment=None, keep_existing_comments=False, strict=False):
    result = PrefixOutput(commented=bool(keep_comments or append_comment))
    flags = dict(exclude_private=exclude_private or bogons, exclude_loopback=exclude_loopback or bogons,
                 exclude_link_local=exclude_link_local or bogons, exclude_multicast=exclude_multicast or bogons,
                 exclude_reserved=exclude_reserved or bogons, exclude_unspecified=True)

    def kept():
        raw = load_comments(source, strict) if result.commented else ((net, '') for net in load_networks(source, strict))
        for net, comment in raw:
            result.input_count += 1
            if next(filter_special((net,), **flags), None) is None:
                continue
            if append_comment:
                comment = apply_append_comment(comment if keep_existing_comments else '',
                                               append_comment, keep_existing_comments)
            result.output_count += 1
            yield (net, comment) if result.commented else net
    result.rows = kept()
    return result


def merge(sources, keep_comments=False, append_comment=None, keep_existing_comments=False,
          strict=False, *, audit=False, compact_audit=False):
    """Source 1 is NEW; Source 2+ form OLD, read in their supplied order.

    OLD keeps its first non-empty comment. NEW comments merge into OLD unless
    an explicit replacement annotation is requested. Audit needs exactly two
    physical sources; computation is identical with or without provenance.
    """
    sources = tuple(sources)
    if audit and len(sources) != 2:
        raise ValueError('Merge audit requires two sources')
    review = MergeAuditBuilder(keep_comments, compact=compact_audit) if audit else None
    result = PrefixOutput(commented=keep_comments)

    def read(source, number):
        if review is not None:
            if isinstance(source, TextSource):
                source = source.text
            rows = review.read(source, number, strict)
        else:
            rows = load_comments(source, strict) if keep_comments else ((net, '') for net in load_networks(source, strict))
        for row in rows:
            result.input_count += 1
            yield row

    old = sources[1:]
    new = sources[:1]
    if keep_comments:
        unique = _comment_map(row for source in old for row in read(source, 2))
        annotation = normalize_comment(append_comment)
        for source in new:
            for net, comment in read(source, 1):
                key = network_key(net)
                combined = merge_comments(comment if keep_existing_comments else '', annotation) if annotation else comment
                if key in unique:
                    unique[key] = combined if annotation and not keep_existing_comments else merge_comments(unique[key], combined)
                else:
                    unique[key] = combined
        result.rows, result.output_count = _comment_rows(unique), len(unique)
        if review is not None:
            result.audit = review.finish()
    else:
        def all_networks():
            for group, number in ((old, 2), (new, 1)):
                for source in group:
                    for net, _ in read(source, number):
                        yield net
        unnested = process_prefixes(all_networks(), aggregate=False)
        result.rows = process_packed(unnested, remove_nested=False, aggregate=True)
        result.output_count = len(result.rows)
        if review is not None:
            result.audit = review.finish(nested_removed=review.unique_prefix_count - len(unnested),
                                         aggregation_reduction=len(unnested) - result.output_count)
    return result


def exclude(source, target, keep_comments=False, append_comment=None, keep_existing_comments=False,
            ipv4_only=False, ipv6_only=False, strict=False, cancelled=None, single_target=False):
    validate_families(ipv4_only, ipv6_only)
    with cancellation_scope(cancelled):
        targets = ([normalize_prefix(target, strict=strict)] if single_target else
                   read_exclusions(exclusion_source(target), strict=strict, cancelled=cancelled))
        result = PrefixOutput(commented=bool(keep_comments or append_comment))
        if append_comment and not keep_existing_comments:
            raw = subtract_networks(load_networks(source, strict), targets, cancelled, packed=True)
            networks = process_prefixes(raw, ipv4_only=ipv4_only, ipv6_only=ipv6_only)
            annotation = normalize_comment(append_comment)
            result.rows = ((net, annotation) for net in networks)
            result.output_count = len(networks)
        elif keep_comments or append_comment:
            prefixes, comments = [], {}
            for net, comment in load_comments(source, strict):
                if (ipv4_only and net.version != 4) or (ipv6_only and net.version != 6):
                    continue
                prefixes.append(net)
                if comment:
                    comments[net] = merge_comments(comments.get(net, ''), comment)
            raw = subtract_networks(prefixes, targets, cancelled)
            raw.sort(key=lambda n: (n.version, int(n.network_address), n.prefixlen))
            index = CommentIndex(comments)
            def rows():
                for net in raw:
                    check_cancelled(cancelled)
                    inherited = index.get(net)
                    if append_comment:
                        inherited = apply_append_comment(inherited, append_comment, keep_existing_comments)
                    yield net, inherited
            result.rows, result.output_count = rows(), len(raw)
        else:
            raw = subtract_networks(load_networks(source, strict), targets, cancelled, packed=True)
            result.rows = process_prefixes(raw, ipv4_only=ipv4_only, ipv6_only=ipv6_only)
            result.output_count = len(result.rows)
        if cancelled is not None:
            result.rows = iter_cancelled(result.rows, cancelled)
        return result


def list_operation(source, ipv4_only=False, ipv6_only=False, keep_comments=False,
                   append_comment=None, keep_existing_comments=False, strict=False,
                   *, operation='optimize', target_v4=24, target_v6=64, target_length=None, cancelled=None, fmt=None):
    check_cancelled(cancelled)
    if operation not in OPERATIONS:
        raise ValueError('Unknown list operation')
    if fmt is not None:
        validate_format(fmt)
    validate_families(ipv4_only, ipv6_only)
    append_comment = clean_annotation(append_comment)
    if fmt is not None:
        validate_format(fmt, bool(keep_comments or append_comment), 'Cannot use comments with CSV format')
    if operation != 'optimize':
        values = ((target_v4, 32, 'IPv4'), (target_v6, 128, 'IPv6')) if target_length is None else ((target_length, 128, 'Target'),)
        for value, maximum, family in values:
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
                raise ValueError(f'{family} target length must be between 0 and {maximum}')
    if operation != 'split':
        with cancellation_scope(cancelled):
            result = optimize(source, ipv4_only, ipv6_only, keep_comments, append_comment, keep_existing_comments, strict)
        if fmt is not None:
            validate_format(fmt, result.commented)
        if operation == 'optimize':
            if cancelled is not None:
                result.rows = iter_cancelled(result.rows, cancelled)
            return result
        with cancellation_scope(cancelled):
            rows = list(result.rows)
        input_count, commented = result.input_count, result.commented
    else:
        rows, input_count = [], 0
        commented = bool(keep_comments or append_comment)
        raw = load_comments(source, strict, cancelled) if commented else ((net, '') for net in load_networks(source, strict, cancelled))
        for net, comment in raw:
            input_count += 1
            if (ipv4_only and net.version != 4) or (ipv6_only and net.version != 6):
                continue
            inherited = comment if keep_comments or keep_existing_comments else ''
            if append_comment:
                inherited = apply_append_comment(inherited, append_comment, keep_existing_comments)
            rows.append((net, inherited) if commented else net)
    total = 0
    def length(net):
        target = target_length if target_length is not None else (target_v4 if net.version == 4 else target_v6)
        maximum = 32 if net.version == 4 else 128
        if target > maximum:
            raise ValueError(f'IPv{net.version} target length must be between 0 and {maximum}')
        return target
    for row in rows:
        check_cancelled(cancelled)
        net = row[0] if commented else row
        total += 1 << max(0, length(net) - net.prefixlen)
        if total > MAX_SPLIT_OUTPUT:
            raise ValueError(f'Split would generate more than {MAX_SPLIT_OUTPUT:,} output prefixes. '
                             'Use a shorter target length or a smaller input. No partial result was produced.')
    def expanded():
        count = 0
        for row in rows:
            net, comment = row if commented else (row, '')
            target = length(net)
            if net.prefixlen < target:
                start = int(net.network_address)
                bits = 32 if net.version == 4 else 128
                size, step = 1 << (bits - net.prefixlen), 1 << (bits - target)
                children = (type(net)((address, target)) for address in range(start, start + size, step))
            else:
                children = (net,)
            for child in children:
                if count % 1024 == 0:
                    check_cancelled(cancelled)
                count += 1
                yield (child, comment) if commented else child
        check_cancelled(cancelled)
    return PrefixOutput(expanded(), commented, input_count, total)


def self_intersect(source, strict=False, name='Source A', cancelled=None):
    with cancellation_scope(cancelled):
        pairs, count, participants, _ = summarize_self_overlaps(load_networks(source, strict), cancelled=cancelled)
        return SelfOverlapResult(pairs=[(child, parent) for parent, child in pairs],
                                 prefixes=sort_networks(participants), overlap_count=count, name=name)


def stats(source, strict=False, *, details=True):
    if not details:
        return StatsResult(**get_prefix_statistics(load_networks(source, strict)))
    summary, families, duplicates = analyze_prefixes(load_networks(source, strict))
    return StatsResult(**summary, ipv4_count=families[4], ipv6_count=families[6], duplicates=duplicates)


def check(target, source, strict=False, *, invalid_target='empty'):
    if invalid_target not in ('empty', 'raise'):
        raise ValueError('Unknown invalid-target policy')
    try:
        item = ipaddress.ip_network(target, strict=False) if '/' in target else ipaddress.ip_address(target)
    except ValueError:
        if invalid_target == 'raise':
            raise ValueError(f'Invalid IP address or prefix {target}') from None
        return CheckResult(target=target)
    containing = []
    for net in load_networks(source, strict):
        if net.version != item.version:
            continue
        matched = item in net if isinstance(item, (ipaddress.IPv4Address, ipaddress.IPv6Address)) else is_subnet_of(item, net)
        if matched:
            containing.append(net)
    return CheckResult(target=target, found=bool(containing), containing_networks=containing)


def diff(new_source, old_source, ipv4_only=False, ipv6_only=False, strict=False):
    validate_families(ipv4_only, ipv6_only)
    def prepare(source):
        return list(optimize(source, ipv4_only, ipv6_only, strict=strict).networks())
    added, removed, unchanged = calculate_diff(prepare(new_source), prepare(old_source))
    return tuple(sort_networks(rows) for rows in (added, removed, unchanged))


def split_prefix(target, length, **options):
    """Single-prefix adapter to the same occurrence-preserving Split contract."""
    net = normalize_prefix(target)
    return list_operation(net, operation='split', target_length=length, **options)


def intersect(sources, *, section='common', missing_source=None, query='', strict=False,
              cancelled=None, directory=None, memory_limit=None):
    """Exact GUI coverage selection; caller closes the returned report."""
    from .comparison import ComparisonFilter, iter_prefix_rows, run_coverage
    if section not in ('common', 'different'):
        raise ValueError('Section must be common or different')
    sources = tuple(sources)
    options = {} if memory_limit is None else {'memory_limit': memory_limit}
    report = run_coverage(sources, [f'Source {i + 1}' for i in range(len(sources))], strict,
                          cancelled=cancelled, directory=directory, **options)
    selection = ComparisonFilter(common=section == 'common', missing_source=missing_source, query=query)
    return report, (row for row, _ in iter_prefix_rows(report, selection, cancelled=cancelled))
