"""GUI presentation adapters over the UI-independent application operations.

No parsing, comment policy, interval algorithm or counting is implemented here.
Pasted strings are explicitly literal; only Path means a GUI input file.
"""
from ..application import operations as ops
from ..application.output_formatter import format_output, format_prefixes, format_statistics
from ..application.sources import InputSource as InputSource, literal, load_networks, load_comments
from .models import OptimizeResult, FilterResult, MergeResult, ExcludeResult


def _load_networks(source, strict=False, cancelled=None):
    return load_networks(literal(source), strict, cancelled)


def _load_with_comments(source, strict=False, cancelled=None):
    return load_comments(literal(source), strict, cancelled)


def _optimize_result(output, fmt, text_only=False, retain_plain=True):
    if not text_only and (output.commented or retain_plain):
        output.rows = list(output.rows)
    text = format_output(output, fmt)
    return OptimizeResult(
        prefixes=output.rows if not text_only and not output.commented and retain_plain else [],
        commented_prefixes=output.rows if not text_only and output.commented else [],
        keep_comments=output.commented, input_count=output.input_count,
        output_count=output.output_count, formatted_text=text,
    )


def run_optimize(source, fmt, ipv4_only=False, ipv6_only=False, keep_comments=False,
                 append_comment=None, keep_existing_comments=False, strict=False, *, text_only=False):
    output = ops.optimize(literal(source), ipv4_only, ipv6_only, keep_comments,
                          append_comment, keep_existing_comments, strict)
    result = _optimize_result(output, fmt, text_only)
    # Existing GUI structured contract exposes both networks and annotated rows
    # in the full-optimize + constant annotation mode.
    if not text_only and append_comment and not keep_existing_comments:
        result.prefixes = [net for net, _ in result.commented_prefixes]
    return result


def run_add(source, new_prefix, fmt, keep_comments=False, append_comment=None,
            keep_existing_comments=False, strict=False):
    output = ops.add(literal(source), new_prefix, keep_comments, append_comment, keep_existing_comments, strict)
    return _optimize_result(output, fmt, retain_plain=False)


def run_filter(source, fmt, exclude_private=False, exclude_loopback=False, exclude_link_local=False,
               exclude_multicast=False, exclude_reserved=False, bogons=False, keep_comments=False,
               append_comment=None, keep_existing_comments=False, strict=False):
    output = ops.filter_rows(literal(source), exclude_private, exclude_loopback, exclude_link_local,
                             exclude_multicast, exclude_reserved, bogons, keep_comments, append_comment,
                             keep_existing_comments, strict)
    text = format_output(output, fmt)
    return FilterResult(original_count=output.input_count,
                        removed_count=output.input_count - output.output_count, formatted_text=text)


def run_merge(source1, source2, fmt, keep_comments=False, append_comment=None,
              keep_existing_comments=False, strict=False, *, compact_audit=False):
    output = ops.merge((literal(source1), literal(source2)), keep_comments, append_comment,
                       keep_existing_comments, strict, audit=True, compact_audit=compact_audit)
    if output.commented:
        output.rows = list(output.rows)
    text = format_output(output, fmt)
    return MergeResult(keep_comments=output.commented, total_count=output.output_count,
                       commented_prefixes=output.rows if output.commented else [],
                       formatted_text=text, audit=output.audit)


def run_self_intersect(source, strict=False, name='Source A', cancelled=None):
    return ops.self_intersect(literal(source), strict, name, cancelled)


def run_exclude(source, target, fmt, keep_comments=False, append_comment=None,
                keep_existing_comments=False, ipv4_only=False, ipv6_only=False, strict=False,
                cancelled=None, single_target=False):
    output = ops.exclude(literal(source), literal(target) if not single_target else target,
                         keep_comments, append_comment, keep_existing_comments, ipv4_only, ipv6_only,
                         strict, cancelled, single_target)
    if output.commented:
        output.rows = list(output.rows)
    text = format_output(output, fmt)
    return ExcludeResult(keep_comments=output.commented, total_count=output.output_count,
                         commented_prefixes=output.rows if output.commented else [], formatted_text=text)


def run_stats(source, strict=False):
    result = ops.stats(literal(source), strict)
    result.formatted_text = format_statistics(result)
    return result


def run_check(target, source, strict=False):
    result = ops.check(target, literal(source), strict)
    if result.found:
        result.formatted_text = format_prefixes(result.containing_networks)
    return result
