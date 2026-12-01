"""Frozen GUI entry: dispatch a headless worker before importing any Qt UI."""
import sys
from prefixopt.gui.isolated_task import dispatch_worker


def smoke_gui():
    """Diagnostic mode: construct every lazy tab using isolated test settings."""
    import tempfile
    from pathlib import Path
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from prefixopt.gui.main_window import MainWindow
    from prefixopt.gui.settings_manager import SettingsManager
    from prefixopt.gui.theme import apply_matrix_theme
    from prefixopt.gui.icons import configure_app_icon

    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix='prefixopt-gui-check-') as directory:
        manager = SettingsManager()
        manager.settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.IniFormat)
        SettingsManager._instance = manager
        configure_app_icon(app)
        apply_matrix_theme(app)
        window = MainWindow()
        for key in window._tab_widgets:
            assert window._tab_widgets[key] is not None
        window.show()
        app.processEvents()
        window.close()
        app.processEvents()
        SettingsManager._instance = None


if __name__ == "__main__":
    if dispatch_worker():
        pass
    elif sys.argv[1:] == ['--prefixopt-smoke-gui']:
        smoke_gui()
    else:
        from prefixopt.gui.app import run_gui
        run_gui()
