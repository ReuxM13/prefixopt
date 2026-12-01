"""Thin CLI adapters to the shared application operations."""
from pathlib import Path
from typing import Optional

import typer

from ..application import operations as ops
from .common import OutputFormat, command_errors, emit_result, input_source

def exclude(
    target: str = typer.Argument(
        ..., help="Prefix to exclude (e.g. 10.0.0.0/8) OR path to file"
    ),
    input_file: Optional[Path] = typer.Argument(
        None, help="Input file with IP prefixes"
    ),
    output_file: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Output file"
    ),
    ipv6_only: bool = typer.Option(
        False, "--ipv6-only", help="Process IPv6 only"
    ),
    ipv4_only: bool = typer.Option(
        False, "--ipv4-only", help="Process IPv4 only"
    ),
    format: OutputFormat = typer.Option(
        OutputFormat.list, "--format", "-f"
    ),
    keep_comments: bool = typer.Option(
        False,
        "--keep-comments",
        help="Preserve comments from input file.",
    ),
    append_comment: Optional[str] = typer.Option(
        None,
        "--append-comment",
        help="Append this comment to all remaining fragments. Existing "
        "comments are removed unless --keep-existing-comments is used.",
    ),
    keep_existing_comments: bool = typer.Option(
        False,
        "--keep-existing-comments",
        help="Keep inherited comments and append the new comment to the end. "
        "Follows the selected operation comment mode when no annotation is supplied.",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Fail on invalid network addresses with host bits set instead "
        "of auto-correcting them.",
    ),
) -> None:
    """Subtract validated exclusions using GUI comment ownership."""
    with command_errors():
        append_comment = ops.clean_annotation(append_comment)
        output = ops.exclude(input_source(input_file), target, keep_comments,
                             append_comment, keep_existing_comments, ipv4_only, ipv6_only, strict)
        message = '[green]Saved {count} prefixes to {path}[/green]' if output.commented else None
        emit_result(output, format, output_file, message)
