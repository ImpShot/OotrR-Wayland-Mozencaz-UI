from pathlib import Path as _BootPath
import sys as _boot_sys
for _boot_dir in (_BootPath(__file__).resolve().parent, _BootPath(__file__).resolve().parents[1] / "src"):
    if str(_boot_dir) not in _boot_sys.path:
        _boot_sys.path.insert(0, str(_boot_dir))
import ast
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando import desktop_shortcuts
from oot_rando.gui_qt.app_icon import ICON_SIZES, apply_qt_app_branding, icon_asset_path
from oot_rando.gui_qt.setup_page import SetupPage
from oot_rando.gui_qt.state import QtAppState

NL = chr(10)
DQ = chr(34)
SQ = chr(39)


class Batch2IconsShortcutsAndSpecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_triforce_pngs_svg_and_multisize_ico_exist_and_load(self):
        for sz in ICON_SIZES:
            p = icon_asset_path(f"triforce_{sz}.png")
            self.assertTrue(p.is_file(), f"Missing {p}")
            with Image.open(p) as im:
                self.assertEqual(im.size, (sz, sz))

        ico_p = icon_asset_path("triforce.ico")
        self.assertTrue(ico_p.is_file())
        raw_ico = ico_p.read_bytes()
        reserved, ico_type, count = struct.unpack("<HHH", raw_ico[:6])
        self.assertEqual((reserved, ico_type), (0, 1))
        self.assertGreaterEqual(count, 6)

        svg_p = icon_asset_path("triforce.svg")
        self.assertTrue(svg_p.is_file())
        ET.fromstring(svg_p.read_text(encoding="utf-8"))

        qicon = apply_qt_app_branding(self._app)
        self.assertFalse(qicon.isNull())
        for sz in (16, 32, 64, 256):
            pm = qicon.pixmap(sz, sz)
            self.assertFalse(pm.isNull())

    def test_linux_desktop_shortcut_handles_spaces_in_paths_and_installs_hicolor_icons(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xdg_home = root / "xdg_data"
            spaced_proj = root / "Storage 2" / "OotrR-Wayland-Qt"
            (spaced_proj / "packaging").mkdir(parents=True)
            (spaced_proj / "packaging" / "launcher.py").write_text("# launcher" + NL, encoding="utf-8")
            fake_py = spaced_proj / ".venv" / "bin" / "python"
            fake_py.parent.mkdir(parents=True)
            fake_py.write_text("#!/bin/sh" + NL, encoding="utf-8")

            with mock.patch("oot_rando.desktop_shortcuts._refresh_linux_desktop_caches"):
                res = desktop_shortcuts.install_start_menu_shortcut(
                    platform_override="linux",
                    xdg_data_home=xdg_home,
                    frozen_override=False,
                    executable_override=fake_py,
                    project_root_override=spaced_proj,
                )

            dfile = Path(res["path"])
            self.assertTrue(dfile.is_file())
            txt = dfile.read_text(encoding="utf-8")
            # Exec= must quote arguments containing spaces, while Path= must NOT have surrounding quotes
            self.assertIn("Exec=" + DQ, txt)
            path_lines = [line.removeprefix("Path=").replace("\\", "/") for line in txt.splitlines() if line.startswith("Path=")]
            self.assertEqual(len(path_lines), 1)
            self.assertFalse(path_lines[0].startswith(DQ) or path_lines[0].endswith(DQ))
            self.assertEqual(Path(path_lines[0]).resolve(), spaced_proj.resolve())
            self.assertIn("Icon=oot-randomizer" + NL, txt)
            self.assertIn("StartupWMClass=oot-randomizer" + NL, txt)
            self.assertTrue((xdg_home / "icons" / "hicolor" / "256x256" / "apps" / "oot-randomizer.png").is_file())
            self.assertTrue((xdg_home / "icons" / "hicolor" / "scalable" / "apps" / "oot-randomizer.svg").is_file())

            st = desktop_shortcuts.shortcut_status(platform_override="linux", xdg_data_home=xdg_home)
            self.assertTrue(st["exists"])

            with mock.patch("oot_rando.desktop_shortcuts._refresh_linux_desktop_caches"):
                self.assertTrue(desktop_shortcuts.remove_start_menu_shortcut(platform_override="linux", xdg_data_home=xdg_home))
            self.assertFalse(dfile.exists())

    def test_windows_start_menu_shortcut_uses_env_vars_and_permanent_ico(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            progs = root / "Programs"
            st_dir = root / "data" / "app"
            fake_exe = root / ("Dan" + SQ + "s Games") / "OoT-Randomizer.exe"
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_bytes(b"MZ")

            captured = {}

            def fake_run(cmd, env=None, **kwargs):
                captured["cmd"] = cmd
                captured["env"] = dict(env or {})
                Path(env["OOTR_LNK_PATH"]).write_bytes(b"LNK")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch("oot_rando.desktop_shortcuts.subprocess.run", side_effect=fake_run):
                res = desktop_shortcuts.install_start_menu_shortcut(
                    platform_override="win32",
                    programs_dir=progs,
                    state_dir_override=st_dir,
                    frozen_override=True,
                    executable_override=fake_exe,
                )

            self.assertTrue(Path(res["path"]).is_file())
            self.assertTrue((st_dir / "triforce.ico").is_file())
            self.assertEqual(Path(captured["env"]["OOTR_TARGET"]).resolve(), fake_exe.resolve())
            self.assertTrue(captured["env"]["OOTR_ICON"].endswith("triforce.ico,0"))
            # Ensure apostrophe path was never interpolated into PowerShell script text
            self.assertNotIn("Dan", captured["cmd"][-1])

            self.assertTrue(desktop_shortcuts.remove_start_menu_shortcut(platform_override="win32", programs_dir=progs))
            self.assertFalse(Path(res["path"]).exists())

    def test_setup_page_surfaces_shortcut_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch("oot_rando.gui_qt.state.STATE", root / "state"):
                state = QtAppState()
                page = SetupPage(state)
                self.assertTrue(hasattr(page, "shortcut_install_btn"))
                self.assertTrue(hasattr(page, "shortcut_remove_btn"))
                self.assertTrue(page.shortcut_install_btn.isEnabled())

    def test_spec_and_windows_manifest_declare_icon_long_paths_and_per_monitor_dpi(self):
        repo_root = Path(__file__).resolve().parent.parent
        spec_path = repo_root / "packaging" / "oot_rando.spec"
        spec_src = spec_path.read_text(encoding="utf-8")
        ast.parse(spec_src, filename=str(spec_path))
        self.assertIn("oot_rando/gui_qt/icons", spec_src)
        self.assertIn("triforce.ico", spec_src)
        self.assertIn("oot_rando.manifest", spec_src)

        manifest_path = repo_root / "packaging" / "oot_rando.manifest"
        manifest_txt = manifest_path.read_text(encoding="utf-8")
        ET.fromstring(manifest_txt)
        self.assertIn("longPathAware", manifest_txt)
        self.assertIn("PerMonitorV2", manifest_txt)


if __name__ == "__main__":
    unittest.main()
