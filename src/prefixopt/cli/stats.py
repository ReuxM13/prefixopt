"""
CLI commands for analytics: ``stats`` and ``check``.

``stats`` prints a table with the raw row count, the optimised row count,
compression ratio, total/unique IP counts and (optionally) a duplicate
breakdown. ``check`` looks up whether a single IP or prefix is covered by
any network in a list.
"""

import sys
from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from ..application import operations as ops
from .common import console, error_console, input_source, command_errors


def stats(
    input_file: Optional[Path] = typer.Argument(
        None, help="Input file (optional if using pipe/stdin)"
    ),
    show_details: bool = typer.Option(
        False, "--details", "-d", help="Show detailed statistics"
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Fail on invalid network addresses with host bits set instead "
        "of auto-correcting them.",
    ),
) -> None:
    """Display statistics for a prefix list."""
    try:
        source = input_source(input_file)
        source_name = input_file.name if input_file else "STDIN"
        analysis = ops.stats(source, strict)
        statistics = {name: getattr(analysis, name) for name in ops.STATISTIC_FIELDS}
        families = {4: analysis.ipv4_count, 6: analysis.ipv6_count}
        duplicates = analysis.duplicates

        # Primary summary table.
        table = Table(title=f"Statistics for {source_name}")
        table.add_column("Metric", style="cyan")
        table.add_column("Value", justify="right", style="magenta")

        table.add_row(
            "Original prefix count",
            str(statistics["original_prefix_count"]),
        )
        table.add_row(
            "Optimized prefix count",
            str(statistics["optimized_prefix_count"]),
        )
        table.add_row(
            "Compression ratio",
            f"{statistics['compression_ratio_percent']}%",
        )
        table.add_row(
            "Original total IPs",
            f"{statistics['original_total_ips']:,}",
        )
        table.add_row(
            "Unique IPs", f"{statistics['unique_ips']:,}"
        )
        table.add_row(
            "Addresses saved",
            f"{statistics['addresses_saved']:,}",
        )

        console.print(table)

        if show_details:
            # Optional second table: protocol breakdown and duplicates.
            console.print("\n[bold]Detailed information:[/bold]")
            ipv4_count, ipv6_count = families[4], families[6]

            detail_table = Table()
            detail_table.add_column("Category", style="cyan")
            detail_table.add_column(
                "Count", justify="right", style="magenta"
            )
            detail_table.add_row("IPv4 prefixes", str(ipv4_count))
            detail_table.add_row("IPv6 prefixes", str(ipv6_count))
            console.print(detail_table)

            if duplicates:
                console.print(
                    "\n[bold yellow]Duplicate Prefixes[/bold yellow]"
                )
                dup_table = Table()
                dup_table.add_column("Prefix", style="yellow")
                dup_table.add_column(
                    "Count", justify="right", style="magenta"
                )
                # Most frequent duplicates first.
                for prefix, count in sorted(
                    duplicates, key=lambda x: x[1], reverse=True
                ):
                    dup_table.add_row(prefix, str(count))
                console.print(dup_table)
            else:
                console.print("[dim]No duplicate prefixes found.[/dim]")

    except Exception as e:
        error_console.print(f"[red]Error: {e}[/red]")
        sys.exit(1)


def check(
    ip_or_prefix: str = typer.Argument(
        ..., help="IP address or prefix to check"
    ),
    input_file: Optional[Path] = typer.Argument(
        None, help="Input file (optional if using pipe/stdin)"
    ),
) -> None:
    """Check whether an IP or prefix is covered by a list."""
    with command_errors():
        result = ops.check(ip_or_prefix, input_source(input_file, 'No input list provided.'), invalid_target='raise')
        if result.found:
            console.print(f"[green]{ip_or_prefix} is contained in:[/green]")
            for net in result.containing_networks:
                console.print(f"  [blue]{net}[/blue]")
        else:
            src = f" in {input_file}" if input_file else ""
            console.print(f"[red]{ip_or_prefix} is not contained in any prefix{src}[/red]")
