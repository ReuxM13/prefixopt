"""CLI transport/presentation only; computation and formatting are shared."""
import sys
from contextlib import contextmanager
from enum import Enum

from rich.console import Console
from rich.markup import escape

from ..application.output_formatter import write_output, write_prefixes
from ..data.atomic_output import atomic_text_writer
from ..data.text_output import text_spool, copy_text

console = Console()
error_console = Console(stderr=True)


class OutputFormat(str, Enum):
    list = 'list'
    csv = 'csv'


def is_interactive():
    try:
        return sys.stdout.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


@contextmanager
def command_errors():
    try:
        yield
    except Exception as exc:
        error_console.print(f'Error: {exc}', style='red', markup=False)
        raise SystemExit(1) from None


def input_source(input_file, message='No input provided.'):
    if input_file is not None:
        return input_file
    if not sys.stdin.isatty():
        return sys.stdin
    raise ValueError(message)


@contextmanager
def output_stream(destination):
    # All commands preserve transactional stdout, including lazy operations:
    # a late parsing/formatting failure never publishes a valid-looking prefix.
    with (atomic_text_writer(destination) if destination is not None else text_spool()) as stream:
        yield stream
        if destination is None:
            copy_text(stream, sys.stdout)


def emit_result(output, fmt, destination, success_message=None):
    with output_stream(destination) as stream:
        count = write_output(stream, output, fmt.value)
    if destination is not None:
        message = success_message or '[green]Saved {count} prefixes to {path} ({fmt})[/green]'
        console.print(message.format(count=count, path=escape(str(destination)), fmt=fmt.value))
    return count


def handle_output(prefixes, fmt, output_file):
    """Compatibility presentation helper, using the same shared formatter."""
    try:
        with output_stream(output_file) as stream:
            count = write_prefixes(stream, prefixes, fmt.value)
        if output_file:
            console.print(f'[green]Saved {count} prefixes to {escape(str(output_file))} ({fmt.value})[/green]')
    except OSError as exc:
        error_console.print(f'Error writing output: {exc}', style='red', markup=False)
        raise SystemExit(1) from None
