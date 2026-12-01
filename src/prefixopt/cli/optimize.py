"""Thin CLI adapters to the shared application operations."""
from pathlib import Path
from typing import Optional

import typer

from ..application import operations as ops
from .common import OutputFormat, console, command_errors, emit_result, input_source

def optimize(
    input_file: Optional[Path] = typer.Argument(
        None, help="Input file (optional if using pipe/stdin)"
    ),
    output_file: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Output file (default: stdout)"
    ),
    ipv6_only: bool = typer.Option(
        False, "--ipv6-only", help="Process IPv6 prefixes only"
    ),
    ipv4_only: bool = typer.Option(
        False, "--ipv4-only", help="Process IPv4 prefixes only"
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
        help="Preserve comments. Disables aggregation and nested cleanup.",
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
    """Optimise a list using the same contract as GUI Optimize."""
    with command_errors():
        append_comment = ops.clean_annotation(append_comment)
        output = ops.list_operation(input_source(input_file), ipv4_only, ipv6_only, keep_comments,
                              append_comment, keep_existing_comments, strict)
        message = '[green]Saved {count} prefixes (with comments) to {path}[/green]' if output.commented else None
        emit_result(output, format, output_file, message)
        if output_file and append_comment and not keep_existing_comments:
            console.print(f'[dim]Input: {output.input_count}, output: {output.output_count}[/dim]')


def add(
    new_prefix: str = typer.Argument(..., help="New prefix to add"),
    input_file: Path = typer.Argument(
        ..., help="Input file with existing IP prefixes"
    ),
    output_file: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Output file (default: stdout)"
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
        help="Preserve comments. Disables aggregation.",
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
    """Add a prefix using GUI comment precedence and counters."""
    with command_errors():
        append_comment = ops.clean_annotation(append_comment)
        output = ops.add(input_file, new_prefix, keep_comments, append_comment, keep_existing_comments, strict)
        message = '[green]Saved {count} prefixes to {path}[/green]' if output.commented else None
        emit_result(output, format, output_file, message)
