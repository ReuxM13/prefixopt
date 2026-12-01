"""Thin CLI adapters to the shared application operations."""
from enum import Enum
from pathlib import Path
from typing import List, Optional

import typer

from ..application import operations as ops
from .common import OutputFormat, command_errors, emit_result, error_console

def merge(
    file1: Path = typer.Argument(..., help="First input file with IP prefixes"),
    file2: Path = typer.Argument(..., help="Second input file with IP prefixes"),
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
        help="Preserve comments. Disables aggregation and CSV format.",
    ),
    append_comment: Optional[str] = typer.Option(
        None,
        "--append-comment",
        help="Append this comment to prefixes coming from the first file. "
        "Works only with --keep-comments.",
    ),
    keep_existing_comments: bool = typer.Option(
        False,
        "--keep-existing-comments",
        help="Keep existing comments from the first file and append the new "
        "comment to the end. Follows the selected operation comment mode when no annotation is supplied.",
    ),
) -> None:
    """Merge NEW (file1) into OLD (file2) using the GUI contract."""
    with command_errors():
        append_comment = ops.clean_annotation(append_comment)
        output = ops.merge((file1, file2), keep_comments, append_comment, keep_existing_comments)
        message = '[green]Merged {count} prefixes to {path}[/green]' if output.commented else None
        emit_result(output, format, output_file, message)


class CoverageSection(str, Enum):
    common = 'common'
    different = 'different'


def intersect(
    files: List[Path] = typer.Argument(..., help='One source=self-overlap; two or more=exact address-space coverage'),
    output_file: Optional[Path] = typer.Option(None, '--output', '-o', help='Output file (default: stdout)'),
    format: OutputFormat = typer.Option(OutputFormat.list, '--format', '-f'),
    strict: bool = typer.Option(False, '--strict', help='Reject network host bits'),
    section: CoverageSection = typer.Option(CoverageSection.common, '--section', help='GUI coverage section'),
    missing_source: Optional[int] = typer.Option(None, '--missing-source', min=1, help='Require absence from this source (1-based)'),
    query: str = typer.Option('', '--query', help='Clip results to this IP/CIDR, as in GUI'),
    report: bool = typer.Option(False, '--report', help='Write a bounded human summary to stderr'),
) -> None:
    """Emit exact coverage, not broad parent networks that merely overlap."""
    with command_errors():
        if len(files) == 1:
            if section != CoverageSection.common or missing_source is not None or query:
                raise ValueError('Coverage filters require at least two sources')
            analysis = ops.self_intersect(files[0], strict, files[0].name)
            output = ops.PrefixOutput(rows=analysis.prefixes, output_count=len(analysis.prefixes))
            emit_result(output, format, output_file)
            if report:
                error_console.print(f'Internal overlaps: {analysis.overlap_count}')
                for child, parent in analysis.pairs:
                    error_console.print(f'{child} is inside {parent}', markup=False)
                if analysis.overlap_count > len(analysis.pairs):
                    error_console.print('Pair preview limited to 500; prefix output is complete.')
        else:
            coverage, rows = ops.intersect(files, section=section.value,
                                            missing_source=None if missing_source is None else missing_source - 1,
                                            query=query, strict=strict)
            try:
                emit_result(ops.PrefixOutput(rows=(row.network for row in rows)), format, output_file)
                if report:
                    error_console.print(f'Sources: {len(files)}; common addresses: {sum(coverage.common.values()):,}; '
                                        f'different addresses: {sum(coverage.different.values()):,}')
            finally:
                coverage.store.close()
