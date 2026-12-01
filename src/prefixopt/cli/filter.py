"""Thin CLI adapters to the shared application operations."""
import sys
from pathlib import Path
from typing import Optional

import typer

from ..application import operations as ops
from .common import OutputFormat, console, command_errors, emit_result, input_source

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
        "Follows the selected operation comment mode when no annotation is supplied.",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Fail on invalid network addresses with host bits set instead "
        "of auto-correcting them.",
    ),
) -> None:
    """Filter without sorting, aggregating or losing duplicate occurrences."""
    with command_errors():
        append_comment = ops.clean_annotation(append_comment)
        output = ops.filter_rows(input_source(input_file), exclude_private, exclude_loopback,
                                 exclude_link_local, exclude_multicast, exclude_reserved, bogons,
                                 keep_comments, append_comment, keep_existing_comments, strict)
        message = '[green]Saved {count} prefixes to {path}[/green]' if output.commented else None
        emit_result(output, format, output_file, message)
        removed = output.input_count - output.output_count
        if removed and (output_file or (format == OutputFormat.list and not output.commented and sys.stdout.isatty())):
            console.print(f'\n[dim]Removed {removed} networks based on filter criteria[/dim]')
