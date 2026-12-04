# PyInstaller spec for standalone OoTR-Logic-Debugger (Linux binary or Windows .exe).
# Build via packaging/build_logic_debugger_linux.sh or packaging/build_logic_debugger_windows.cmd.
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / 'src'
PKG = SRC / 'oot_rando'

datas = [
    (str(PKG / 'logic' / 'world'), 'oot_rando/logic/world'),
    (str(PKG / 'game' / 'label_overrides.json'), 'oot_rando/game'),
    (str(PKG / 'tracker' / 'map_pins.json'), 'oot_rando/tracker'),
    (str(PKG / 'tracker' / 'check_twins.json'), 'oot_rando/tracker'),
]

hiddenimports = (
    collect_submodules('oot_rando.debugger')
    + collect_submodules('oot_rando.tracker')
    + collect_submodules('oot_rando.logic')
    + collect_submodules('oot_rando.formats')
    + collect_submodules('oot_rando.game')
    + collect_submodules('oot_rando.catalog')
    + collect_submodules('oot_rando.patching')
    + collect_submodules('oot_rando.randomizer')
    + ['oead', 'byml', 'evfl', 'zstandard']
)

a = Analysis(
    [str(ROOT / 'packaging' / 'debugger_launcher.py')],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=[
        'pytest', 'numpy', 'matplotlib',
        'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick',
        'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtQml', 'PySide6.QtQuick',
        'PySide6.QtQuickWidgets', 'PySide6.Qt3DCore', 'PySide6.QtMultimedia',
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

if sys.platform.startswith('linux'):
    _host_sys_libs = ('libfontconfig.so', 'libfreetype.so', 'libharfbuzz.so', 'libexpat.so', 'libz.so', 'libz-')
    a.binaries = [b for b in a.binaries if not Path(b[0]).name.startswith(_host_sys_libs)]

_triforce_ico = PKG / 'gui_qt' / 'icons' / 'triforce.ico'
_win_manifest = ROOT / 'packaging' / 'oot_rando.manifest'

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='OoTR-Logic-Debugger',
    icon=str(_triforce_ico) if _triforce_ico.is_file() else None,
    manifest=str(_win_manifest) if (sys.platform == 'win32' and _win_manifest.is_file()) else None,
    console=False,
    upx=False,
    strip=False,
)
