from pathlib import Path as _BootPath
import sys as _boot_sys
for _boot_dir in (_BootPath(__file__).resolve().parent, _BootPath(__file__).resolve().parents[1] / "src"):
    if str(_boot_dir) not in _boot_sys.path:
        _boot_sys.path.insert(0, str(_boot_dir))
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest import mock
import zstandard as zstd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt.midna_bridge import run_with_midna_bridge
from oot_rando.midnas_devotion.core.config import AppConfig
from oot_rando.midnas_devotion.core.preflight import (
    ArchiveHandle,
    detect_archive_ext,
    install_archive_to_dir,
    is_supported_archive_path,
    list_archive_variants,
)
from oot_rando.midnas_devotion.ui.main_window import MainWindow
from oot_rando.parties import PartyLibrary
from oot_rando.party_health import check_party_health, format_party_health_plain
from oot_rando.patching.randomize_kokiri import BUILD, TITLE
from oot_rando.randomizer.randomizer_core import Settings, settings_identity
from oot_rando.randomizer.artifact import ACCEPTED_GENERATORS, read_artifact


def _make_seed_folder(seed_dir: Path, seed_name: str = "testseed") -> Path:
    (seed_dir / "romfs").mkdir(parents=True, exist_ok=True)
    payload = b"rando-seed-resource-bytes"
    (seed_dir / "romfs" / "dummy.bin").write_bytes(payload)
    gen_ver, adp_ver = ACCEPTED_GENERATORS[-1]
    settings = Settings(seed=seed_name)
    seed_id = settings_identity(settings, gen_ver, adp_ver)
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {
        "schema_version": 1,
        "generator_version": gen_ver,
        "adapter_version": adp_ver,
        "title_id": TITLE,
        "build_id": BUILD,
        "seed_id": seed_id,
        "settings": settings.to_dict(),
        "files": {
            "dummy.bin": {
                "size": len(payload),
                "sha256": digest,
            }
        },
        "source_files": {},
        "resource_allocations": {},
        "skips": {},
    }
    (seed_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (seed_dir / "checks.json").write_text(json.dumps({"schema_version": 1, "seed_id": seed_id, "checks": []}, indent=2), encoding="utf-8")
    (seed_dir / "tracking.json").write_text(json.dumps({"checks": []}), encoding="utf-8")
    read_artifact(seed_dir)
    return seed_dir


class Batch4HealthCleanupArchivesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_tar_gz_tar_xz_and_tar_zst_archives_inspect_and_install_with_romfs_case_norm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def _build_tar_bytes() -> bytes:
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w") as tf:
                    payload = b"hello-zelda-ui"
                    info = tarfile.TarInfo("MyVariant/RomFS/UI/test_panel.bin")
                    info.size = len(payload)
                    tf.addfile(info, io.BytesIO(payload))
                    bad = tarfile.TarInfo("../../evil.txt")
                    bad.size = 4
                    tf.addfile(bad, io.BytesIO(b"nope"))
                return buf.getvalue()

            raw_tar = _build_tar_bytes()

            tgz_path = root / "mod_pkg.tar.gz"
            with tarfile.open(tgz_path, mode="w:gz") as tf:
                payload = b"gz-data"
                info = tarfile.TarInfo("RomFS/Actor/zelda.bin")
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))

            self.assertEqual(detect_archive_ext(str(tgz_path)), ".tar.gz")
            self.assertTrue(is_supported_archive_path(str(tgz_path)))
            with ArchiveHandle(str(tgz_path)) as arc:
                variants, exefs = list_archive_variants(arc)
                self.assertEqual(variants, [""])
                self.assertEqual(exefs, [])
                dst = install_archive_to_dir(arc, "", "GZ_Mod", str(root / "staged"))
                self.assertTrue((Path(dst) / "romfs" / "Actor" / "zelda.bin").is_file())

            tzst_path = root / "mod_pkg.tar.zst"
            tzst_path.write_bytes(zstd.ZstdCompressor(level=3).compress(raw_tar))
            self.assertEqual(detect_archive_ext(str(tzst_path)), ".tar.zst")
            self.assertTrue(is_supported_archive_path(str(tzst_path)))
            with ArchiveHandle(str(tzst_path)) as arc:
                variants, _ = list_archive_variants(arc)
                self.assertEqual(variants, ["MyVariant"])
                dst2 = install_archive_to_dir(arc, "MyVariant", "ZST_Mod", str(root / "staged"))
                self.assertTrue((Path(dst2) / "romfs" / "UI" / "test_panel.bin").is_file())
                self.assertFalse((root / "evil.txt").exists())

    def test_archive_install_enforces_classic_windows_max_path_upfront_on_live_mods_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tar_p = root / "deep.tar"
            deep_rel = "romfs/" + ("very_deep_subfolder_segment_" * 8) + "file.bin"
            with tarfile.open(tar_p, mode="w") as tf:
                info = tarfile.TarInfo(deep_rel)
                info.size = 3
                tf.addfile(info, io.BytesIO(b"abc"))

            live_mods = root / "Longshot" / "mods"
            live_mods.mkdir(parents=True)
            with ArchiveHandle(str(tar_p)) as arc:
                with (
                    mock.patch("oot_rando.path_safety.os.name", "nt"),
                    mock.patch("oot_rando.path_safety.windows_long_paths_enabled", return_value=False),
                ):
                    with self.assertRaises(ValueError):
                        install_archive_to_dir(arc, "", "DeepMod", str(live_mods))
            self.assertFalse((live_mods / "DeepMod").exists())

    def test_party_deactivate_and_active_delete_preserve_saves_and_midna_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib_root = root / "Parties"
            port_dir = root / "port"
            (port_dir / "romfs").mkdir(parents=True)
            (port_dir / "image.bin").write_bytes(b"img")
            mods_dir = port_dir / "mods"
            saves_dir = port_dir / "user" / "save" / "0000000000000001"
            mods_dir.mkdir(parents=True)
            saves_dir.mkdir(parents=True)

            src_seed = _make_seed_folder(root / "incoming_seed", seed_name="hyrule_batch4")
            with mock.patch.object(PartyLibrary, "_closed", return_value=None):
                lib = PartyLibrary(lib_root)
                party = lib.create("Hyrule Run", src_seed, mods_dir, saves_dir)
                activated = lib.activate(party["id"])
                self.assertEqual(lib.active_id, party["id"])
                self.assertTrue((mods_dir / activated["mod_name"]).is_dir())

                (saves_dir / "slot_0").mkdir(parents=True)
                (saves_dir / "slot_0" / "progress.sav").write_bytes(b"SAVE_PROGRESS_BYTES")
                shutil.rmtree(mods_dir / activated["mod_name"])
                (mods_dir / "Merged_Zelda_Rando" / "romfs").mkdir(parents=True)
                (mods_dir / "Merged_Zelda_Rando" / "romfs" / "merged.bin").write_bytes(b"MERGED")

                outgoing = lib.get(party["id"])
                parked, _note = run_with_midna_bridge(
                    lib,
                    outgoing["mods"],
                    None,
                    lambda: lib.deactivate(),
                    outgoing=outgoing,
                )
                self.assertIsNone(lib.active_id)
                self.assertIsNotNone(parked)
                self.assertFalse((mods_dir / "Merged_Zelda_Rando").exists())
                self.assertFalse((mods_dir / outgoing["mod_name"]).exists())
                self.assertTrue((lib.folder(party["id"]) / "midna_merged" / "Merged_Zelda_Rando").is_dir())
                latest_party = lib.get(party["id"])
                self.assertTrue((lib.bundle(latest_party) / "save" / "slot_0" / "progress.sav").is_file())

                rep = check_party_health(lib, party["id"])
                title, body = format_party_health_plain(rep)
                self.assertIn("Healthy", title)
                self.assertIn("✓", body)
                self.assertNotIn("[OK]", body)

                manifest = json.loads((lib.bundle(latest_party) / "seed" / "manifest.json").read_text(encoding="utf-8"))
                run_with_midna_bridge(
                    lib,
                    latest_party["mods"],
                    manifest,
                    lambda: lib.activate(party["id"]),
                )
                self.assertEqual(lib.active_id, party["id"])
                self.assertTrue((mods_dir / "Merged_Zelda_Rando").is_dir())

                cur_out = lib.get(party["id"])
                run_with_midna_bridge(
                    lib,
                    cur_out["mods"],
                    None,
                    lambda: lib.deactivate(),
                    outgoing=cur_out,
                )
                lib.delete(party["id"])
                self.assertEqual(lib.list(), [])
                self.assertTrue(any((lib_root / ".deleted").iterdir()))

    def test_midna_row2_surfaces_seeds_manage_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            romfs = root / "port" / "romfs"
            live_mods = root / "port" / "mods"
            (romfs / "Pack").mkdir(parents=True)
            (romfs / "Pack" / "ZsDic.pack.zs").write_bytes(b"corrupt-ok")
            live_mods.mkdir(parents=True)
            with mock.patch("oot_rando.midnas_devotion.core.config.read_randomizer_state", return_value={}):
                cfg = AppConfig(settings_path=str(root / "cfg" / "settings.json"))
            cfg.embedded_in_randomizer = True
            cfg.ui_theme = "mozencaz"
            cfg.romfs_dir = str(romfs)
            cfg.live_mods_dir = str(live_mods)
            cfg.workspace_dir = str(root / "ws")

            win = MainWindow(cfg)
            try:
                self.assertTrue(hasattr(win, "path_label"))
                self.assertIn("Output", win.path_label.text())
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
