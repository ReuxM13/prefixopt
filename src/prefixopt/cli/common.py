"""
Shared utilities for CLI commands.

Contains:
    * :class:`OutputFormat` - enum of the supported output formats.
    * :data:`console`       - shared Rich Console used for coloured messages.
    * :func:`handle_output` - write an iterable of networks to stdout or a file
                              in either list (one per line) or CSV format.
"""

import sys
from contextlib import nullcontext
from enum import Enum
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from typing import Iterable, Optional, Union

from rich.console import Console

from ..data.atomic_output import atomic_text_writer

# One console is shared across commands so Rich's colour/terminal detection is
# configured consistently for the whole process.
console = Console()
error_console = Console(stderr=True)


def is_interactive() -> bool:
    """Return True when both stdout and stderr are attached to a TTY.

    Live spinners and progress bars are only enabled interactively; when the
    output is piped/redirected we suppress them so no control characters or
    stray newlines leak into the machine-readable data on stdout.
    """
    try:
        return sys.stdout.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


class OutputFormat(str, Enum):
    """Output format used by commands that emit a plain prefix list.

    ``list`` produces one prefix per line; ``csv`` produces a single
    comma-separated line (useful for shell one-liners).
    """

    list = "list"
    csv = "csv"


def handle_output(
    prefixes: Iterable[Union[IPv4Network, IPv6Network]],
    fmt: OutputFormat,
    output_file: Optional[Path],
) -> None:
    """Write networks to stdout or to ``output_file`` in the chosen format.

    The function streams the input iterable rather than materialising it, so
    very large outputs can be written without loading everything into RAM.

    Args:
        prefixes:     Networks to emit.
        fmt:          List or CSV.
        output_file:  Destination path, or ``None`` for stdout.

    Exits:
        Calls ``sys.exit(1)`` if the output file cannot be opened/written.
    """
    count = 0
    try:
        context = atomic_text_writer(output_file) if output_file else nullcontext(sys.stdout)
        with context as file_handle:
            for i, prefix in enumerate(prefixes):
                if fmt == OutputFormat.csv:
                    file_handle.write(("," if i else "") + str(prefix))
                else:
                    file_handle.write(str(prefix) + "\n")
                count = i + 1
            if fmt == OutputFormat.csv and count:
                file_handle.write("\n")
        if output_file:
            console.print(f"[green]Saved {count} prefixes to {output_file} ({fmt.value})[/green]")
    except OSError as exc:
        error_console.print(f"[red]Error writing output: {exc}[/red]")
        sys.exit(1)
