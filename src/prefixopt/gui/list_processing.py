"""GUI list adapter; all operation rules live in application.operations."""
from ..application.operations import MAX_SPLIT_OUTPUT as MAX_SPLIT_OUTPUT, OPERATIONS as OPERATIONS
from ..application import operations as ops
from ..application.sources import literal
from .services import _optimize_result


def run_list_operation(source, fmt='list', ipv4_only=False, ipv6_only=False, keep_comments=False,
                       append_comment=None, keep_existing_comments=False, strict=False, *,
                       operation='optimize', target_v4=24, target_v6=64, cancelled=None, text_only=False):
    output = ops.list_operation(literal(source), ipv4_only, ipv6_only, keep_comments,
                                append_comment, keep_existing_comments, strict, operation=operation,
                                target_v4=target_v4, target_v6=target_v6, cancelled=cancelled, fmt=fmt)
    result = _optimize_result(output, fmt, text_only)
    if not text_only and operation == 'optimize' and (append_comment or '').strip() and not keep_existing_comments:
        result.prefixes = [net for net, _ in result.commented_prefixes]
    return result
