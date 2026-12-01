"""Lightweight console entry: GUI startup does not need Typer/Rich commands.

All CLI arguments (including ``gui --help``) still go through the original
Typer application. Only the exact GUI launch takes the smaller path.
"""

import sys


def main():
    if sys.argv[1:] != ["gui"]:
        from .main import app
        return app()

    return _run_gui()


def _run_gui():
    if not (3, 10) <= sys.version_info[:2] < (3, 15):
        print("GUI requires Python 3.10–3.14. CLI/core support Python 3.9+.", file=sys.stderr)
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


def gui_main():
    """Console-less entry with a version/dependency guard before Qt imports."""
    raise SystemExit(_run_gui())
