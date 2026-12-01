"""Thin CLI adapters to the shared application operations."""
from pathlib import Path
from typing import Optional

import typer

from ..application import operations as ops
from .common import OutputFormat, console, command_errors, emit_result, input_source

def split(
    target_length: int = typer.Argument(
        ..., help="Target length (e.g. 24); already smaller networks stay unchanged"
    ),
    prefix: Optional[str] = typer.Argument(
        None,
        help="Prefix to split. Optional if file/stdin used.",
    ),
    input_file: Optional[Path] = typer.Option(
        None, "--file", "-i", help="Input file"
    ),
    output_file: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Output file (default: stdout)",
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
        help="Preserve parent comments on generated subnets.",
    ),
    append_comment: Optional[str] = typer.Option(
        None,
        "--append-comment",
        help="Append this comment to all generated subnets. Existing comments "
        "are removed unless --keep-existing-comments is used.",
    ),
    keep_existing_comments: bool = typer.Option(
        False,
        "--keep-existing-comments",
        help="Keep existing parent comments and append the new comment to the "
        "end. Follows the selected operation comment mode when no annotation is supplied.",
    ),
) -> None:
    """Split with GUI preflight and its shared 500,000-occurrence limit."""
    with command_errors():
        append_comment = ops.clean_annotation(append_comment)
        options = dict(keep_comments=keep_comments, append_comment=append_comment,
                       keep_existing_comments=keep_existing_comments)
        if input_file is None and prefix is not None:
            output = ops.split_prefix(prefix, target_length, **options)
        else:
            output = ops.list_operation(input_source(input_file), operation='split',
                                        target_length=target_length, **options)
        emit_result(output, format, output_file,
                    '[green]Generated {count} subnets[/green]' if output.commented else None)
        if output_file and not output.commented:
            console.print(f'[green]Generated {output.output_count} subnets[/green]')
