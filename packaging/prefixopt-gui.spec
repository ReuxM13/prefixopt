# Build ON the target OS in a clean environment containing only .[gui].
# Default: onedir (no large _MEI bootstrap copy).
# Optional legacy onefile: PREFIXOPT_ONEFILE=1 python -m PyInstaller ...
import os
import sys
from pathlib import Path

root = Path(SPECPATH).resolve().parent
onefile = os.environ.get("PREFIXOPT_ONEFILE") == "1"
analysis = Analysis(
    [str(root / "packaging" / "gui_entry.py")],
    pathex=[str(root / "src")],
    binaries=[],
    datas=[],  # Icons/indicators are compiled into resources_rc.
    hiddenimports=["prefixopt.gui.services", "prefixopt.gui.list_processing",
                   "prefixopt.gui.comparison"] + [
        "prefixopt.gui.tabs." + path.stem
        for path in (root / "src" / "prefixopt" / "gui" / "tabs").glob("*.py")
        if path.stem != "__init__"
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "PySide6.QtMultimedia", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "PySide6.QtXml",
        "PySide6.QtPdf", "PySide6.Qt3DCore",
    ],
    noarchive=False,
)
# In the verified Linux build these two optional plugins are the only direct
# dependents of QtNetwork. No VNC server or TUIO touch listener is needed.
# Do not extrapolate this native-library pruning to untested target platforms.
if sys.platform.startswith("linux"):
    blocked = {"libqvnc.so", "libqtuiotouchplugin.so", "libQt6Network.so.6"}
    analysis.binaries = [entry for entry in analysis.binaries
                         if Path(entry[0]).name not in blocked]
    analysis.datas = [entry for entry in analysis.datas
                     if Path(entry[0]).name not in blocked]
pyz = PYZ(analysis.pure)
if onefile:
    exe = EXE(
        pyz, analysis.scripts, analysis.binaries, analysis.datas, [],
        name="prefixopt-gui", debug=False, bootloader_ignore_signals=False,
        strip=False, upx=False, console=False,
        icon=str(root / "src" / "prefixopt" / "gui" / "icon.ico"),
    )
else:
    exe = EXE(
        pyz, analysis.scripts, [], exclude_binaries=True,
        name="prefixopt-gui", debug=False, bootloader_ignore_signals=False,
        strip=False, upx=False, console=False,
        icon=str(root / "src" / "prefixopt" / "gui" / "icon.ico"),
    )
    bundle = COLLECT(exe, analysis.binaries, analysis.datas,
                     strip=False, upx=False, name="prefixopt-gui")
