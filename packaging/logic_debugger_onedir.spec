# PyInstaller onedir spec for fast-starting Linux AppImage (and optional folder distribution).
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

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='oot_rando_debugger',
    console=False,
    upx=False,
    strip=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='oot_rando_debugger',
)
