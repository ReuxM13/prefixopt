"""Lightweight console entry: GUI startup does not need Typer/Rich commands.

All CLI arguments (including ``gui --help``) still go through the original
Typer application. Only the exact GUI launch takes the smaller path.
"""

import sys


def main():
    if sys.argv[1:] != ["gui"]:
        from .main import app
        return app()

    if sys.version_info < (3, 10):
        print("GUI requires Python 3.10 or newer. CLI/core support Python 3.9.", file=sys.stderr)
        return 1
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print('GUI dependencies are not installed. Install with: pip install "prefixopt[gui]"', file=sys.stderr)
        return 1
    try:
        from .gui.app import run_gui
        run_gui()
    except Exception as exc:
        print(f"Error starting GUI: {exc}", file=sys.stderr)
        return 1
    return 0
