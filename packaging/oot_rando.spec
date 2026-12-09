# PyInstaller spec: one portable executable (Windows .exe or Linux binary).
# Build with packaging/build_windows.cmd or packaging/build_linux.sh.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / 'src'
PKG = SRC / 'oot_rando'

datas = [
    (str(PKG / 'logic' / 'world'), 'oot_rando/logic/world'),
    (str(PKG / 'game' / 'label_overrides.json'), 'oot_rando/game'),
    # Map Tracker pin corrections (tracker/map_pins.py).
    (str(PKG / 'tracker' / 'map_pins.json'), 'oot_rando/tracker'),
    # Checks listed twice, linked by hand (tracker/check_twins.py).
    (str(PKG / 'tracker' / 'check_twins.json'), 'oot_rando/tracker'),
    # Our own sketches of areas the game has no map of (tracker/custom_maps.py).
    (str(PKG / 'tracker' / 'placeholder_maps.json'), 'oot_rando/tracker'),
    # Title screen badge image (patching/title_badge.py).
    (str(PKG / 'patching' / 'title_badge.rgba.zlib'), 'oot_rando/patching'),
    (str(PKG / 'patching' / 'source_textures'), 'oot_rando/patching/source_textures'),
    (str(PKG / 'patching' / 'song_textures'), 'oot_rando/patching/song_textures'),
    (str(PKG / 'patching' / 'key_assets'), 'oot_rando/patching/key_assets'),
    (str(PKG / 'patching' / 'soul_assets'), 'oot_rando/patching/soul_assets'),
    (str(PKG / 'companion_mod'), 'oot_rando/companion_mod'),
    # Icon extraction: in process (Pillow and texture2ddecoder are bundled), or by path with
    # HookshotBuilder's Python.
    (str(PKG / 'tracker' / 'icon_extract.py'), 'oot_rando/tracker'),
    (str(ROOT / 'README.md'), '.'),
    (str(PKG / 'midnas_devotion' / 'assets'), 'oot_rando/midnas_devotion/assets'),
    (str(PKG / 'gui' / 'icons'), 'oot_rando/gui/icons'),
    (str(PKG / 'gui_qt' / 'icons'), 'oot_rando/gui_qt/icons'),
    (str(PKG / 'gui_qt' / 'check_mark.svg'), 'oot_rando/gui_qt'),
    (str(PKG / 'gui_qt' / 'chevron_down.svg'), 'oot_rando/gui_qt'),
    (str(PKG / 'gui_qt' / 'radio_dot.svg'), 'oot_rando/gui_qt'),
]
# Bundle 7-Zip CLI (7z.exe + 7z.dll) on Windows for zero-install .7z / .rar extraction.
_vendor_7z = PKG / 'midnas_devotion' / 'vendor' / '7zip'
if sys.platform == 'win32':
    _7z_search = [
        _vendor_7z,
        Path('C:/Program Files/7-Zip'),
        Path('C:/Program Files (x86)/7-Zip'),
    ]
    for _zdir in _7z_search:
        if (_zdir / '7z.exe').is_file() and (_zdir / '7z.dll').is_file():
            datas.append((str(_zdir / '7z.exe'), 'oot_rando/midnas_devotion/vendor/7zip'))
            datas.append((str(_zdir / '7z.dll'), 'oot_rando/midnas_devotion/vendor/7zip'))
            if (_zdir / 'License.txt').is_file():
                datas.append((str(_zdir / 'License.txt'), 'oot_rando/midnas_devotion/vendor/7zip'))
            break
# Sources copied into the Archipelago .apworld (``python -m oot_rando apworld``).
sys.path.insert(0, str(SRC))
from oot_rando.archipelago.apworld_build import DOCS, OPTIONS, TEMPLATE, VENDORED  # noqa: E402
for _name in VENDORED + DOCS + (TEMPLATE, OPTIONS):
    _parent = Path(_name).parent.as_posix()
    datas.append((str(PKG / _name), 'oot_rando' + ('' if _parent == '.' else '/' + _parent)))
datas += collect_data_files('ainb')
datas += collect_data_files('certifi')
hiddenimports = (
    [m for m in collect_submodules('oot_rando') if not m.rsplit('.', 1)[-1].startswith('libchaos_cuda')]
    + collect_submodules('ainb') + collect_submodules('evfl')
    + collect_submodules('websockets') + collect_submodules('oead')
    + collect_submodules('restbl') + collect_submodules('byml')
)

a = Analysis(
    [str(ROOT / 'packaging' / 'launcher.py')],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=hiddenimports + ['yaml', 'PIL.Image', 'PIL.ImageTk', 'texture2ddecoder', 'PySide6.QtDBus'],
    excludes=['pytest', 'numpy', 'matplotlib', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets', 'PySide6.Qt3DCore'],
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
    name='OoT-Randomizer',
    icon=str(_triforce_ico) if _triforce_ico.is_file() else None,
    manifest=str(_win_manifest) if (sys.platform == 'win32' and _win_manifest.is_file()) else None,
    console=False,          # graphical application; the CLI stays available from the sources
    upx=False,
    strip=False,
)
