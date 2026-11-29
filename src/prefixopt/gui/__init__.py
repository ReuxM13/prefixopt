"""
Optional PySide6 desktop GUI for prefixopt.

This package is only imported when the user runs ``prefixopt gui`` or imports
``prefixopt.gui`` directly; the CLI can run without PySide6 installed.

Submodule overview:
    app.py              - QApplication bootstrap, theming and entry point.
    main_window.py      - top-level window, tab bar, menus/shortcuts.
    models.py           - dataclasses returned by the service layer.
    services.py         - bridges the core algorithms to GUI operations.
    output_formatter.py - turns result networks/models into display text.
    settings_manager.py - persistent UI settings (QSettings wrapper).
    comparison_worker.py - cancellable QThread tasks used by tabs and exports.
    tabs/               - one QWidget per operation (optimize, merge, ...).
    widgets/            - reusable composite widgets (input/output panels).

Logging is initialized explicitly by run_gui; importing this package never writes files.
"""

import logging
import logging.handlers
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent.parent.parent / "log"


def _setup_logging() -> bool:
    """Enable bounded app-local logging when writable; never block startup."""
    global LOG_DIR
    from .comparison_store import application_directory
    # LOG_DIR may be overridden by embedding callers/tests.
    if LOG_DIR == Path(__file__).resolve().parent.parent.parent.parent / "log":
        LOG_DIR = application_directory() / "log"
    logger = logging.getLogger("prefixopt.gui")
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in logger.handlers):
        return True
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            LOG_DIR / "prefixopt_gui.log", maxBytes=2 * 1024 * 1024,
            backupCount=3, encoding="utf-8",
        )
    except OSError:
        logger.warning("File logging unavailable; using stderr. Installation may be read-only.")
        return False
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    return True
