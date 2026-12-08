from pathlib import Path as _BootPath
import sys as _boot_sys
for _boot_dir in (_BootPath(__file__).resolve().parent, _BootPath(__file__).resolve().parents[1] / "src"):
    if str(_boot_dir) not in _boot_sys.path:
        _boot_sys.path.insert(0, str(_boot_dir))
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import oead
import zstandard as zstd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.midnas_devotion.core.config import AppConfig
from oot_rando.midnas_devotion.core.merger import BuildOptions, run_build
from oot_rando.midnas_devotion.ui.main_window import MainWindow


def _write_valid_zsdic(romfs_dir: Path) -> None:
    pack_dir = romfs_dir / "Pack"
    pack_dir.mkdir(parents=True, exist_ok=True)
    writer = oead.SarcWriter(endian=oead.Endianness.Little)
    raw_dict = b"0123456789abcdef" * 16
    writer.files["pack.zsdic"] = raw_dict
    writer.files["zs.zsdic"] = raw_dict
    _, sarc_bytes = writer.write()
    compressed = zstd.ZstdCompressor(level=3).compress(bytes(sarc_bytes))
    (pack_dir / "ZsDic.pack.zs").write_bytes(compressed)


class OutFoldersLoadoutAndOnboardingPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_out_folder_presets_save_apply_rename_delete_and_non_destructive_custom_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            romfs = root / "port" / "romfs"
            live_mods = root / "port" / "mods"
            custom_out = root / "eden_load" / "mods_target"
            ws = root / "ws"
            _write_valid_zsdic(romfs)
            (live_mods / "LiveModA" / "romfs").mkdir(parents=True)
            (live_mods / "LiveModA" / "romfs" / "test.txt").write_text("live-a", encoding="utf-8")
            (live_mods / "LiveModB" / "romfs").mkdir(parents=True)
            (live_mods / "LiveModB" / "romfs" / "test_b.txt").write_text("live-b", encoding="utf-8")

            with mock.patch("oot_rando.midnas_devotion.core.config.read_randomizer_state", return_value={}):
                cfg = AppConfig(settings_path=str(root / "cfg" / "settings.json"))
            cfg.romfs_dir = str(romfs)
            cfg.live_mods_dir = str(live_mods)
            cfg.workspace_dir = str(ws)
            cfg.custom_out_dir = str(custom_out)
            cfg.sandbox_mode = False
            cfg.save_out_folder_preset("Eden Custom")

            self.assertEqual(cfg.active_out_mode, "custom")
            self.assertEqual(Path(cfg.target_mods_dir), custom_out)

            # Building into Custom Out with only LiveModA enabled must NOT move LiveModB out of live_mods
            run_build(cfg, BuildOptions(enabled_standalone_names=["LiveModA"]), log=lambda _m: None)
            self.assertTrue((custom_out / "LiveModA" / "romfs" / "test.txt").is_file())
            self.assertFalse((custom_out / "LiveModB").exists())
            self.assertTrue((live_mods / "LiveModB" / "romfs" / "test_b.txt").is_file())

            # Rename & reload check
            cfg.rename_out_folder_preset("Eden Custom", "Eden Out")
            self.assertIn("Eden Out", cfg.list_out_folder_presets())
            cfg.sandbox_mode = True
            cfg.custom_out_dir = ""
            self.assertEqual(cfg.active_out_mode, "sandbox")
            cfg.apply_out_folder_preset("Eden Out")
            self.assertEqual(cfg.active_out_mode, "custom")
            self.assertEqual(Path(cfg.target_mods_dir), custom_out)
            self.assertTrue(cfg.delete_out_folder_preset("Eden Out"))
            self.assertEqual(cfg.list_out_folder_presets(), {})

    def test_relocation_notice_survives_headless_sync_until_acknowledged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v_old = root / "channels" / "stable" / "v3.1.0"
            v_new = root / "channels" / "stable" / "v3.2.0"
            for v in (v_old, v_new):
                _write_valid_zsdic(v / "romfs")
                (v / "mods").mkdir(parents=True)
                (v / "image.bin").write_bytes(b"img")
            (v_old / "mods" / "Classic_UI" / "romfs").mkdir(parents=True)
            settings_file = root / "cfg" / "settings.json"

            with mock.patch("oot_rando.midnas_devotion.core.config.read_randomizer_state", return_value={}):
                cfg1 = AppConfig(settings_path=str(settings_file))
                cfg1.workspace_dir = str(root / "ws")
                cfg1.sync_from_randomizer(str(v_old / "mods"), persist=True)
                cfg1.sync_from_randomizer(str(v_new / "mods"), persist=True)
                self.assertIsNotNone(cfg1.longshot_relocation_info)

                cfg2 = AppConfig(settings_path=str(settings_file))
                self.assertIsNotNone(cfg2.longshot_relocation_info)
                self.assertEqual(cfg2.longshot_relocation_info["standalone_mods"], ["Classic_UI"])
                cfg2.acknowledge_relocation_notice(cfg2.longshot_relocation_info["key"])

                cfg3 = AppConfig(settings_path=str(settings_file))
                self.assertIsNone(cfg3.longshot_relocation_info)

    def test_main_window_surfaces_out_folders_and_survives_corrupt_zsdic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            romfs = root / "port" / "romfs"
            live_mods = root / "port" / "mods"
            (romfs / "Pack").mkdir(parents=True)
            # Intentionally corrupt ZsDic.pack.zs to verify UI never crashes on load
            (romfs / "Pack" / "ZsDic.pack.zs").write_bytes(b"corrupt-zsdic")
            live_mods.mkdir(parents=True)
            with mock.patch("oot_rando.midnas_devotion.core.config.read_randomizer_state", return_value={}):
                cfg = AppConfig(settings_path=str(root / "cfg" / "settings.json"))
            cfg.embedded_in_randomizer = True
            cfg.ui_theme = "araragi"
            cfg.romfs_dir = str(romfs)
            cfg.live_mods_dir = str(live_mods)
            cfg.workspace_dir = str(root / "ws")

            win = MainWindow(cfg)
            try:
                self.assertIn("Output", win.path_label.text())
                cfg.sandbox_mode = False
                win._update_mode_ui()
                self.assertIn(str(live_mods), win.path_label.text())
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
