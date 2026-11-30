"""
CLI command: ``filter`` - remove special-use IP ranges from a list.

Removes networks matching any of the selected categories (private, loopback,
link-local, multicast, reserved, and/or the catch-all ``--bogons`` flag). By
design the filter does *not* aggregate or sort; it only drops rows.

The command also supports comment mode (``--keep-comments`` /
``--append-comment``); when active the output is rendered as commented lines
and CSV is unavailable.
"""

import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import typer

from ..comments import merge_comments, normalize_comment
from ..core.operations.filter import filter_special
from ..data.atomic_output import atomic_text_writer
from ..data.text_output import text_spool, copy_text
from ..data.file_reader import (
    read_networks,
    read_prefixes_with_comments,
    read_stream,
    read_stream_with_comments,
)
from .common import OutputFormat, console, error_console


class _InputReadError(RuntimeError):
    """Keep input I/O failures distinct from the historical output diagnostic."""


@contextmanager
def _output_stream(destination, commented):
    context = atomic_text_writer(destination) if destination else text_spool()
    try:
        with context as stream:
            yield stream
    except OSError as exc:
        if commented:
            raise
        error_console.print(f"[red]Error writing output: {exc}[/red]")
        sys.exit(1)


def _guard_input(source):
    try:
        yield from source
    except OSError as exc:
        raise _InputReadError(str(exc)) from exc


def _filter_flags(bogons: bool, **flags: bool) -> dict[str, bool]:
    """Resolve individual filter flags against the ``--bogons`` shortcut.

    When ``bogons`` is True every special-range category is enabled regardless
    of the individual flags. Otherwise the passed flags are returned as-is.
    """
    if bogons:
        return {
            "exclude_private": True,
            "exclude_loopback": True,
            "exclude_link_local": True,
            "exclude_multicast": True,
            "exclude_reserved": True,
            "exclude_unspecified": True,
        }
    return {key: value for key, value in flags.items() if key != "bogons"}


def filter(
    input_file: Optional[Path] = typer.Argument(
        None, help="Input file (optional if using pipe/stdin)"
    ),
    output_file: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Output file (default: stdout)"
    ),
    exclude_private: bool = typer.Option(
        False, "--no-private", help="Exclude Private networks (RFC 1918, ULA)"
    ),
    exclude_loopback: bool = typer.Option(
        False, "--no-loopback", help="Exclude Loopback (127.x.x.x, ::1)"
    ),
    exclude_link_local: bool = typer.Option(
        False,
        "--no-link-local",
        help="Exclude Link-Local (169.254.x.x, fe80::)",
    ),
    exclude_multicast: bool = typer.Option(
        False, "--no-multicast", help="Exclude Multicast"
    ),
    exclude_reserved: bool = typer.Option(
        False, "--no-reserved", help="Exclude IETF Reserved networks"
    ),
    bogons: bool = typer.Option(
        False,
        "--bogons",
        help="Apply all fixed special-use categories (not a live routing feed). Mixed networks are errors.",
    ),
    format: OutputFormat = typer.Option(
        OutputFormat.list,
        "--format",
        "-f",
        help="Output format: 'list' (1 per line) or 'csv' (single line, comma-separated)",
    ),
    keep_comments: bool = typer.Option(
        False,
        "--keep-comments",
        help="Preserve comments from the input list.",
    ),
    append_comment: Optional[str] = typer.Option(
        None,
        "--append-comment",
        help="Append this comment to all output prefixes. Existing comments "
        "are removed unless --keep-existing-comments is used.",
    ),
    keep_existing_comments: bool = typer.Option(
        False,
        "--keep-existing-comments",
        help="Keep existing comments and append the new comment to the end. "
        "Requires --append-comment.",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Fail on invalid network addresses with host bits set instead "
        "of auto-correcting them.",
    ),
) -> None:
    """Filter out special types of networks."""
    try:
        # Commented output is line-based; combining it with CSV makes no sense.
        if keep_comments and format == OutputFormat.csv:
            error_console.print(
                "[red]Error: Cannot use --keep-comments with CSV format.[/red]"
            )
            sys.exit(1)
        if append_comment and format == OutputFormat.csv:
            error_console.print(
                "[red]Error: Cannot use --append-comment with CSV format.[/red]"
            )
            sys.exit(1)
        if keep_existing_comments and not append_comment:
            error_console.print(
                "[red]Error: --keep-existing-comments requires "
                "--append-comment.[/red]"
            )
            sys.exit(1)

        flags = _filter_flags(
            bogons=bogons,
            exclude_private=exclude_private,
            exclude_loopback=exclude_loopback,
            exclude_link_local=exclude_link_local,
            exclude_multicast=exclude_multicast,
            exclude_reserved=exclude_reserved,
            exclude_unspecified=True,
        )

        commented_mode = keep_comments or bool(append_comment)

        # Pick the right reader depending on source (file vs STDIN) and mode.
        if input_file:
            source = (
                read_prefixes_with_comments(input_file, strict=strict)
                if commented_mode
                else read_networks(input_file, strict=strict)
            )
        elif not sys.stdin.isatty():
            source = (
                read_stream_with_comments(sys.stdin, strict=strict)
                if commented_mode
                else read_stream(sys.stdin, strict=strict)
            )
        else:
            error_console.print("[red]Error: No input provided.[/red]")
            sys.exit(1)

        # Preserve transactional stdout semantics: a bad final JSON item or
        # strict line must not leak an otherwise valid prefix of the output.
        # Stage only compact text for stdout (not IPNetwork graphs). Files are
        # streamed directly into the existing atomic writer. No new temporary
        # file dependency is introduced for piped/read-only installations.
        original_count = remaining_count = 0
        with _output_stream(output_file, commented_mode) as stream:
            for item in _guard_input(source):
                original_count += 1
                net, comment = item if commented_mode else (item, "")
                if next(filter_special((net,), **flags), None) is None:
                    continue
                if commented_mode and append_comment:
                    base = comment if keep_existing_comments else ""
                    comment = merge_comments(base, normalize_comment(append_comment))
                if format == OutputFormat.csv:
                    stream.write(("," if remaining_count else "") + str(net))
                else:
                    stream.write(str(net))
                    if commented_mode and comment:
                        stream.write(" " + comment)
                    stream.write("\n")
                remaining_count += 1
            if format == OutputFormat.csv and remaining_count:
                stream.write("\n")
            if not output_file:
                copy_text(stream, sys.stdout)
        removed_count = original_count - remaining_count
        if output_file:
            if commented_mode:
                console.print(f"[green]Saved {remaining_count} prefixes to {output_file}[/green]")
            else:
                console.print(f"[green]Saved {remaining_count} prefixes to {output_file} ({format.value})[/green]")

        # Avoid polluting piped CSV output with a trailing status message.
        if output_file or (
            format == OutputFormat.list
            and sys.stdout.isatty()
            and not commented_mode
        ):
            if removed_count > 0:
                console.print(
                    f"\n[dim]Removed {removed_count} networks based on "
                    "filter criteria[/dim]"
                )

    except Exception as e:
        error_console.print(f"[red]Error: {e}[/red]")
        sys.exit(1)
