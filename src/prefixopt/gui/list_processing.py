"""Unified list operation; never aggregate *after* splitting.

Optimize delegates to the existing service (including its comment policy).
Split preserves input order, duplicates and nesting. Expansion is preflighted
for the entire output, before generating any child networks.
"""

from typing import Callable, Optional

from ..comments import apply_append_comment
from ..core.operations.coverage import ComparisonCancelled
from .models import OptimizeResult
from .output_formatter import format_prefixes
from .services import InputSource, _load_networks, _load_with_comments, run_optimize

MAX_SPLIT_OUTPUT = 500_000
OPERATIONS = ("optimize", "split", "optimize_split")


def run_list_operation(
    source: InputSource,
    fmt: str = "list",
    ipv4_only: bool = False,
    ipv6_only: bool = False,
    keep_comments: bool = False,
    append_comment: Optional[str] = None,
    keep_existing_comments: bool = False,
    strict: bool = False,
    *,
    operation: str = "optimize",
    target_v4: int = 24,
    target_v6: int = 64,
    cancelled: Optional[Callable[[], bool]] = None,
    text_only: bool = False,
) -> OptimizeResult:
    """Run Optimize, Split or Optimize → Split using separate family masks.

    Already smaller/equal networks pass through unchanged: splitting never
    adds addresses. Limits include duplicate occurrences, not only unique nets.
    The optimize-only branch intentionally retains the v6 service semantics.
    text_only is the GUI path: retain the complete text/counts, but not a
    second expanded list of network objects. Structured results remain the
    default for programmatic callers.
    """
    def checkpoint():
        if cancelled is not None and cancelled():
            raise ComparisonCancelled()

    checkpoint()
    if operation not in OPERATIONS:
        raise ValueError("Unknown list operation")
    if fmt not in ("list", "csv"):
        raise ValueError("Unknown output format")
    if ipv4_only and ipv6_only:
        raise ValueError("Choose IPv4 only OR IPv6 only, not both")
    append_comment = (append_comment or "").strip() or None
    if (keep_comments or append_comment) and fmt == "csv":
        raise ValueError("Cannot use comments with CSV format")
    if operation != "optimize":
        for value, maximum, family in ((target_v4, 32, "IPv4"), (target_v6, 128, "IPv6")):
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
                raise ValueError(f"{family} target length must be between 0 and {maximum}")

    if operation != "split":
        result = run_optimize(
            source, fmt, ipv4_only, ipv6_only, keep_comments,
            append_comment, keep_existing_comments, strict,
            text_only=text_only and operation == "optimize",
        )
        checkpoint()
        if operation == "optimize":
            if text_only:
                result.prefixes.clear()
                result.commented_prefixes.clear()
            return result
        # Keep objects, not a reparse of formatted text. Annotate only once.
        rows = result.commented_prefixes if result.keep_comments else result.prefixes
        input_count = result.input_count
        commented_output = result.keep_comments
        result.formatted_text = ""  # release the intermediate formatted output
    else:
        rows = []
        input_count = 0
        commented_output = bool(keep_comments or append_comment)
        raw = (_load_with_comments(source, strict) if commented_output else
               ((net, "") for net in _load_networks(source, strict)))
        for net, comment in raw:
            checkpoint()
            input_count += 1
            if (ipv4_only and net.version != 4) or (ipv6_only and net.version != 6):
                continue
            inherited = comment if keep_comments or keep_existing_comments else ""
            if append_comment:
                inherited = apply_append_comment(inherited, append_comment, keep_existing_comments)
            rows.append((net, inherited) if commented_output else net)

    # Unannotated rows are networks, not (network, empty-string) tuples.
    # Preflight every occurrence before generating any output.
    total = 0
    for row in rows:
        checkpoint()
        net = row[0] if commented_output else row
        target = target_v4 if net.version == 4 else target_v6
        total += 1 << max(0, target - net.prefixlen)
        if total > MAX_SPLIT_OUTPUT:
            raise ValueError(
                f"Split would generate more than {MAX_SPLIT_OUTPUT:,} output prefixes. "
                "Use a shorter target length or a smaller input. No partial result was produced."
            )

    def expanded_rows():
        count = 0
        for row in rows:
            checkpoint()
            net, comment = row if commented_output else (row, "")
            target = target_v4 if net.version == 4 else target_v6
            if net.prefixlen < target:
                # ipaddress.subnets touches cached broadcast/hostmask objects
                # on every retained parent. Integer steps need neither cache.
                start = int(net.network_address)
                size = 1 << (net.max_prefixlen - net.prefixlen)
                step = 1 << (net.max_prefixlen - target)
                cls = type(net)
                children = (cls((address, target)) for address in range(start, start + size, step))
            else:
                children = (net,)
            for child in children:
                if count % 1024 == 0:
                    checkpoint()
                count += 1
                yield (child, comment) if commented_output else child
        checkpoint()

    # The GUI needs the full text and counts, not a second complete result
    # made of IPNetwork objects. Structured callers retain the old default.
    output = expanded_rows() if text_only else list(expanded_rows())
    text = format_prefixes([], fmt, commented=output) if commented_output else format_prefixes(output, fmt)
    checkpoint()
    return OptimizeResult(
        prefixes=output if not text_only and not commented_output else [],
        commented_prefixes=output if not text_only and commented_output else [],
        keep_comments=commented_output, input_count=input_count,
        output_count=total, formatted_text=text,
    )
