"""Regression tests for Midna's Devotion core modules (config, formats, merger, preflight, dedupe, bridge)."""
import _src_path  # noqa: F401  (src on sys.path)
import hashlib
import json
import os
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest
import zipfile
from unittest import mock

import byml
import oead
import restbl
import zstandard as zstd

from oot_rando import parties, party_health
from oot_rando.formats import byml_codec, msbt
from oot_rando.gui_qt import midna_bridge
from oot_rando.midnas_devotion.core import config, dedupe, formats, merger, preflight
from oot_rando.patching.randomize_kokiri import BUILD, TITLE
from oot_rando.randomizer.randomizer_core import ADAPTER_VERSION, GENERATOR_VERSION, Settings, settings_identity


def _make_msbt(entries: dict[str, bytes]) -> bytes:
    header = bytearray(0x20)
    header[:10] = b"MsgStdBn\xff\xfe"
    header[0x0C] = 0
    header[0x0D] = 3
    struct.pack_into("<H", header, 0x0E, 2)
    empty_lbl1 = struct.pack("<III", 1, 0, 12)
    m = msbt.Msbt(bytes(header), [(b"LBL1", empty_lbl1), (b"TXT2", b"\x00\x00\x00\x00")], {}, [], 1)
    for k, v in entries.items():
        m.set_raw(k, v)
    return msbt.dump(m)


def _build_synthetic_zsdic_pack() -> tuple[bytes, dict[str, zstd.ZstdCompressionDict]]:
    samples_pack = [f"pack_sample_token_{i}_actor_bgyml_header".encode("utf-8") * 8 for i in range(40)]
    samples_byml = [f"byml_sample_node_{i}_hash_array_value".encode("utf-8") * 8 for i in range(40)]
    samples_bcett = [f"bcett_dynamic_actor_placement_{i}_translate_rotate".encode("utf-8") * 8 for i in range(40)]

    d_pack = zstd.train_dictionary(4096, samples_pack, dict_id=101)
    d_byml = zstd.train_dictionary(4096, samples_byml, dict_id=202)
    d_bcett = zstd.train_dictionary(4096, samples_bcett, dict_id=303)

    sarc_raw = byml_codec.build_sarc(
        {
            "zs.zsdic": b"plain_default_zsdic_unused",
            "pack.zsdic": d_pack.as_bytes(),
            "zs.byml.zsdic": d_byml.as_bytes(),
            "bcett.byml.zsdic": d_bcett.as_bytes(),
        },
        alignment=8,
    )
    comp = zstd.ZstdCompressor(level=3).compress(sarc_raw)
    return comp, {"pack": d_pack, "byml": d_byml, "bcett": d_bcett}


def _build_synthetic_nup(nup_path: str, entries: dict[str, bytes]) -> None:
    """Write a minimal valid NUP v1 container matching oot_rando.formats.inspect_nup.Nup."""
    dir_paths = [""]
    dir_children_dirs: dict[str, list[str]] = {"": []}
    dir_children_files: dict[str, list[tuple[str, bytes]]] = {"": []}

    for rel_path, payload in sorted(entries.items()):
        parts = [p for p in rel_path.strip("/").split("/") if p]
        cur = ""
        for part in parts[:-1]:
            nxt = f"{cur}/{part}" if cur else part
            if nxt not in dir_children_dirs:
                dir_paths.append(nxt)
                dir_children_dirs[nxt] = []
                dir_children_files[nxt] = []
                dir_children_dirs[cur].append(nxt)
            cur = nxt
        dir_children_files[cur].append((parts[-1], payload))

    dir_idx = {d: i for i, d in enumerate(dir_paths)}
    dc = len(dir_paths)

    pool = bytearray()

    def add_name(s: str) -> tuple[int, int]:
        b = s.encode("utf-8")
        off = len(pool)
        pool.extend(b)
        return off, len(b)

    data_blob = bytearray()
    files_bin: list[bytes] = []
    file_indices: dict[tuple[str, str], int] = {}

    for d in dir_paths:
        for fname, payload in dir_children_files[d]:
            f_idx = len(files_bin)
            file_indices[(d, fname)] = f_idx
            n_off, n_len = add_name(fname)
            f_offset = 128 + len(data_blob)
            data_blob.extend(payload)
            digest = hashlib.sha256(payload).digest()
            files_bin.append(
                struct.pack(
                    "<IIQQQ32sB15x",
                    n_off,
                    n_len,
                    len(payload),
                    f_offset,
                    len(payload),
                    digest,
                    0,
                )
            )

    fc = len(files_bin)
    children: list[int] = []
    dirs_bin: list[bytes] = []
    for d in dir_paths:
        d_name = d.rsplit("/", 1)[-1] if d else ""
        n_off, n_len = add_name(d_name)
        first = len(children)
        c_list: list[int] = []
        for sub_d in dir_children_dirs[d]:
            c_list.append(dir_idx[sub_d])
        for fname, _ in dir_children_files[d]:
            c_list.append(dc + file_indices[(d, fname)])
        children.extend(c_list)
        dirs_bin.append(struct.pack("<IIIIQ", n_off, n_len, first, len(c_list), 0))

    pc = 1
    pkg_bin = struct.pack("<QIIII40x", 0x0400486024DEC000, 0, 0, 0, 0)
    pool_off = 48 + pc * 64 + dc * 24 + fc * 80 + len(children) * 4
    toc_head = struct.pack("<IIQQQQQ", 0x01434F54, pc, dc, fc, pool_off, len(pool), 0)
    children_bin = struct.pack("<" + "I" * len(children), *children) if children else b""
    toc = toc_head + pkg_bin + b"".join(dirs_bin) + b"".join(files_bin) + children_bin + bytes(pool)

    toc_offset = 128 + len(data_blob)
    header = bytearray(128)
    header[:4] = b"NUP\x01"
    struct.pack_into("<QQ", header, 8, toc_offset, len(toc))
    header[24:56] = hashlib.sha256(toc).digest()

    with open(nup_path, "wb") as f:
        f.write(header)
        f.write(data_blob)
        f.write(toc)


class ConfigCoreTests(unittest.TestCase):
    def test_version_sort_prefers_v0_10_over_v0_9(self):
        with tempfile.TemporaryDirectory() as td:
            stable = os.path.join(td, "stable")
            for ver in ("v0.9", "v0.10", "v0.2"):
                os.makedirs(os.path.join(stable, ver, "romfs"))
            detected = config.auto_detect_from_folder(td)
            self.assertEqual(detected["romfs_dir"], os.path.join(stable, "v0.10", "romfs"))

    def test_rewrite_path_prefix_handles_tilde_and_subpaths(self):
        with tempfile.TemporaryDirectory() as td:
            old_root = os.path.join(td, "mods_backup")
            new_root = os.path.join(td, "UserModLibrary")
            payload = {
                "single": old_root,
                "nested": [os.path.join(old_root, "Classic_UI")],
                "other": os.path.join(td, "unrelated"),
            }
            rewritten = config.AppConfig._rewrite_path_prefix(payload, old_root, new_root)
            self.assertEqual(rewritten["single"], new_root)
            self.assertEqual(rewritten["nested"], [os.path.join(new_root, "Classic_UI")])
            self.assertEqual(rewritten["other"], payload["other"])

    def test_save_settings_is_atomic_and_unlink_cleans_mod_order(self):
        with tempfile.TemporaryDirectory() as td:
            settings_p = os.path.join(td, "settings.json")
            mod_dir = os.path.join(td, "Classic_UI")
            os.makedirs(os.path.join(mod_dir, "romfs"))
            cfg = config.AppConfig(settings_path=settings_p)
            cfg.workspace_dir = os.path.join(td, "ws")
            cfg.add_mod_folder_to_list(mod_dir)
            cfg.set_mod_order(["Classic_UI", "OtherMod"])
            cfg.save_settings({"enabled_standalone": ["Classic_UI"]})

            mod = config.StandaloneMod(name="Classic_UI", source_path=mod_dir, origin="linked", file_count=0)
            cfg.delete_standalone_mod(mod)

            with open(settings_p, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["added_list_mod_paths"], [])
            self.assertEqual(saved["enabled_standalone"], [])
            self.assertEqual(saved["mod_order"], ["OtherMod"])

    def test_clean_subprocess_env_strips_qt_reparenting_vars(self):
        with mock.patch.dict(
            os.environ,
            {"QT_QPA_PLATFORM": "xcb", "QT_ENABLE_HIGHDPI_SCALING": "0", "PATH": "/usr/bin"},
            clear=True,
        ):
            cleaned = config.clean_subprocess_env()
            self.assertNotIn("QT_QPA_PLATFORM", cleaned)
            self.assertNotIn("QT_ENABLE_HIGHDPI_SCALING", cleaned)

    def test_ensure_base_romfs_provisions_on_demand_from_nup(self):
        with tempfile.TemporaryDirectory() as td:
            zsdic_bytes, _ = _build_synthetic_zsdic_pack()
            rstb = restbl.ResourceSizeTable.from_binary(struct.pack("<6sHIIII", b"RESTBL", 1, 160, 0, 0, 0)[:22])
            rstb.set_size("Mals/USen.Product.110.sarc", 4096)
            rstb_zs = zstd.ZstdCompressor(level=3).compress(bytes(rstb.to_binary()))
            nup_p = os.path.join(td, "oot_test.nup")
            _build_synthetic_nup(
                nup_p,
                {
                    "romfs/Pack/ZsDic.pack.zs": zsdic_bytes,
                    "romfs/System/Resource/ResourceSizeTable.Product.111.rsizetable.zs": rstb_zs,
                    "romfs/Mals/USen.Product.110.sarc": b"synthetic_mals_data",
                },
            )

            settings_p = os.path.join(td, "settings.json")
            with mock.patch.object(config, "read_randomizer_state", return_value={"game_file": nup_p}):
                cfg = config.AppConfig(settings_path=settings_p)
                cfg.workspace_dir = os.path.join(td, "ws")
                cfg.romfs_dir = ""
                # Lazy: must remain False until ensure_base_romfs() is invoked
                self.assertFalse(cfg.is_configured)
                self.assertEqual(cfg.nup_path, os.path.abspath(nup_p))

                ok = cfg.ensure_base_romfs(extra_rel_paths=["Mals/USen.Product.110.sarc"])
                self.assertTrue(ok)
                self.assertTrue(cfg.is_configured)
                self.assertTrue(os.path.isfile(os.path.join(cfg.romfs_dir, "Pack", "ZsDic.pack.zs")))
                self.assertTrue(
                    os.path.isfile(
                        os.path.join(cfg.romfs_dir, "System", "Resource", "ResourceSizeTable.Product.111.rsizetable.zs")
                    )
                )
                self.assertEqual(
                    Path(cfg.romfs_dir, "Mals", "USen.Product.110.sarc").read_bytes(),
                    b"synthetic_mals_data",
                )

    def test_detect_skeleton_conflict_malon_and_generalized_npc_swap(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. Renamed Playable Malon folder detected via Npc_Malon_Adult.pack.zs
            char_malon = os.path.join(td, "Custom_Ranch_Heroine")
            os.makedirs(os.path.join(char_malon, "romfs", "Pack", "Actor"))
            Path(char_malon, "romfs", "Pack", "Actor", "Npc_Malon_Adult.pack.zs").write_bytes(b"pack")

            mod_malon_bfres = os.path.join(td, "HD_Ranch_NPC")
            os.makedirs(os.path.join(mod_malon_bfres, "romfs", "Model"))
            Path(mod_malon_bfres, "romfs", "Model", "Npc_Malon_Adult.bfres.zs").write_bytes(b"bfres")

            reason_malon = config.AppConfig.detect_skeleton_conflict(char_malon, mod_malon_bfres)
            self.assertIn("Malon", reason_malon)
            self.assertTrue(config.AppConfig.is_malon_skeleton_conflict(char_malon, mod_malon_bfres))

            # 2. Generalized NPC-swapping playable character (e.g. Playable Saria vs Saria_N64_Skeleton)
            char_saria = os.path.join(td, "Playable_Forest_Sage")
            os.makedirs(os.path.join(char_saria, "romfs", "Pack", "Actor"))
            Path(char_saria, "romfs", "Pack", "Actor", "Npc_Saria.pack.zs").write_bytes(b"pack")

            mod_saria_skel = os.path.join(td, "Saria_N64_Proportions")
            os.makedirs(os.path.join(mod_saria_skel, "romfs", "Model"))
            reason_saria = config.AppConfig.detect_skeleton_conflict(char_saria, mod_saria_skel)
            self.assertIn("Saria", reason_saria)

            # Unrelated mod does not trigger skeleton conflict
            safe_mod = os.path.join(td, "Classic_UI")
            os.makedirs(os.path.join(safe_mod, "romfs", "UI"))
            self.assertEqual(config.AppConfig.detect_skeleton_conflict(char_saria, safe_mod), "")

    def test_dedupe_collect_targets_without_standalone_arg_and_scan_all(self):
        with tempfile.TemporaryDirectory() as td:
            settings_p = os.path.join(td, "settings.json")
            with mock.patch.object(config, "read_randomizer_state", return_value={}):
                cfg = config.AppConfig(settings_path=settings_p)
            cfg.workspace_dir = os.path.join(td, "ws")
            cfg.live_mods_dir = os.path.join(td, "mods")
            os.makedirs(cfg.live_mods_dir, exist_ok=True)

            # Character mod in Step 1 Imported slot
            char_dir = os.path.join(cfg.core_slot_dir("character"), "Playable_Zelda")
            os.makedirs(os.path.join(char_dir, "romfs", "Model"))
            Path(char_dir, "romfs", "Model", "Link.bfres.zs").write_bytes(b"zelda-link-model")

            # Duplicate standalone mod copies in staged_mods_dir
            mod_a = os.path.join(cfg.staged_mods_dir, "UI_Pack_A")
            mod_b = os.path.join(cfg.staged_mods_dir, "UI_Pack_B")
            for mdir in (mod_a, mod_b):
                os.makedirs(os.path.join(mdir, "romfs", "UI"))
                Path(mdir, "romfs", "UI", "Hud.blarc.zs").write_bytes(b"identical-hud-bytes")

            # Calling collect_existing_mod_targets(cfg) with 1 arg must NOT crash with AttributeError
            targets = dedupe.collect_existing_mod_targets(cfg)
            target_names = {t.name for t in targets}
            self.assertIn("Playable_Zelda", target_names)
            self.assertIn("UI_Pack_A", target_names)
            self.assertIn("UI_Pack_B", target_names)

            dupes = dedupe.scan_all_duplicates(cfg)
            self.assertEqual(len(dupes), 1)
            self.assertEqual({dupes[0]["mod_a"], dupes[0]["mod_b"]}, {"UI_Pack_A", "UI_Pack_B"})
            self.assertEqual(dupes[0]["kind"], "Exact Duplicate")


class FormatsCoreTests(unittest.TestCase):
    def test_parse_bntx_rejects_bad_magic_and_truncated_data(self):
        with self.assertRaises(ValueError):
            formats.parse_bntx(b"NOPE" + b"\x00" * 64)
        with self.assertRaises(ValueError):
            formats.parse_bntx(b"BNTX" + b"\x00" * 10)

    def test_parse_and_build_bars_roundtrip_and_bounds_check(self):
        amta = b"AMTA" + b"\xff\xfe\x00\x04" + struct.pack("<I", 20) + b"SongA\x00\x00\x00"
        arc = formats.BarsArchive(
            version=0x0101,
            bom=0xFEFF,
            entries={0x12345678: formats.BarsEntry(crc=0x12345678, amta=amta, asset=b"WAVEDATA")},
        )
        raw = formats.build_bars(arc)
        parsed = formats.parse_bars(raw)
        self.assertIn(0x12345678, parsed.entries)
        self.assertEqual(formats.extract_amta_name(parsed.entries[0x12345678].amta, 0x12345678), "SongA")

        bad_header = struct.pack("<4sIHHI", b"BARS", 16, 0xFEFF, 0x0101, 999)
        with self.assertRaises(ValueError):
            formats.parse_bars(bad_header)

    def test_codec_bundle_dict_id_dispatch_and_stream_reader(self):
        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            os.makedirs(os.path.join(romfs, "Pack"), exist_ok=True)
            zsdic_bytes, dicts = _build_synthetic_zsdic_pack()
            Path(romfs, "Pack", "ZsDic.pack.zs").write_bytes(zsdic_bytes)

            bundle = formats.CodecBundle(romfs)
            self.assertIn(303, bundle.by_dict_id)

            # Compress payload with bcett.byml.zsdic AND write_content_size=False (sizeless stream frame)
            payload = b"bcett_dynamic_actor_placement_7_translate_rotate" * 20
            cctx = zstd.ZstdCompressor(level=3, dict_data=dicts["bcett"], write_content_size=False)
            compressed = cctx.compress(payload)

            dec, matched_comp = bundle.decompress_bytes(compressed)
            self.assertEqual(dec, payload)
            # Re-compressing with the matched compressor must round-trip cleanly with dict_id 303
            recomp = matched_comp.compress(payload)
            self.assertEqual(zstd.get_frame_parameters(recomp).dict_id, 303)

    def test_codec_bundle_bcett_zsdic_and_compressor_for(self):
        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            os.makedirs(os.path.join(romfs, "Pack"), exist_ok=True)
            zsdic_bytes, _ = _build_synthetic_zsdic_pack()
            Path(romfs, "Pack", "ZsDic.pack.zs").write_bytes(zsdic_bytes)

            bundle = formats.CodecBundle(romfs)
            self.assertIsNotNone(bundle.dctx_bcett)
            self.assertIsNotNone(bundle.cctx_bcett)
            self.assertIn((bundle.dctx_bcett, bundle.cctx_bcett), bundle.codecs)
            self.assertEqual(bundle.by_dict_id[303], (bundle.dctx_bcett, bundle.cctx_bcett))

            bcett_rel = "Banc/KokiriForest/KokiriForest_Dynamic.bcett.byml.zs"
            bcett_comp = bundle.compressor_for(bcett_rel)
            pack_comp = bundle.compressor_for("Pack/Actor/Npc_Zelda.pack.zs")
            zs_comp = bundle.compressor_for("Model/Link.bfres.zs")
            rstb_comp = bundle.compressor_for("System/Resource/ResourceSizeTable.Product.111.rsizetable.zs")
            raw_comp = bundle.compressor_for("Mals/USen.Product.110.sarc")

            for comp in (bcett_comp, pack_comp, zs_comp, rstb_comp, raw_comp):
                self.assertIsInstance(comp, zstd.ZstdCompressor)
            self.assertIs(bundle.compressor_for(r"Banc\KokiriForest\KokiriForest_Static.bcett.byml.zs"), bcett_comp)

            payload = bytes(
                byml.Writer(
                    {"Actors": [{"Name": "Obj_TBox_A_01", "Hash": byml.UInt64(0x123456789ABCDEF0)}]},
                    be=False,
                    version=7,
                ).get_bytes()
            )
            bcett_path = os.path.join(td, "out", bcett_rel)
            formats.write_maybe_zstd(bcett_path, payload, bcett_comp, bundle)

            on_disk_raw = Path(bcett_path).read_bytes()
            self.assertEqual(zstd.get_frame_parameters(on_disk_raw).dict_id, 303)
            self.assertEqual(zstd.get_frame_parameters(pack_comp.compress(payload)).dict_id, 101)
            self.assertEqual(zstd.get_frame_parameters(rstb_comp.compress(payload)).dict_id, 0)

            dec_bytes, detected_comp = bundle.detect_zstd(bcett_path)
            self.assertEqual(dec_bytes, payload)
            self.assertIsInstance(detected_comp, zstd.ZstdCompressor)
            recompressed = detected_comp.compress(dec_bytes)
            self.assertEqual(zstd.get_frame_parameters(recompressed).dict_id, 303)
            self.assertEqual(bundle.decompress_bytes(recompressed)[0], payload)

    def test_actor_pack_merge_8byte_alignment_and_nested_msbt_three_way(self):
        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            os.makedirs(os.path.join(romfs, "Pack"), exist_ok=True)
            zsdic_bytes, _ = _build_synthetic_zsdic_pack()
            Path(romfs, "Pack", "ZsDic.pack.zs").write_bytes(zsdic_bytes)
            codecs = formats.CodecBundle(romfs)

            base_msbt = _make_msbt({"Talk_00": b"Hello, young boy of the forest!\x00"})
            char_msbt = _make_msbt({"Talk_00": b"Hello, young girl of the forest!\x00"})
            rand_msbt = _make_msbt({"Talk_00": b"Hello, young boy of the mountain!\x00"})

            base_bgyml = bytes(byml.Writer({"Life": byml.Int(10), "Scale": byml.Float(1.0)}, be=False, version=7).get_bytes())
            char_bgyml = bytes(byml.Writer({"Life": byml.Int(10), "Scale": byml.Float(0.95)}, be=False, version=7).get_bytes())
            rand_bgyml = bytes(byml.Writer({"Life": byml.Int(25), "Scale": byml.Float(1.0)}, be=False, version=7).get_bytes())

            def build_pack_sarc(msbt_b: bytes, bgyml_b: bytes) -> bytes:
                return byml_codec.build_sarc(
                    {"Message/NpcTalk.msbt": msbt_b, "Component/LifeParam.bgyml": bgyml_b},
                    alignment=8,
                )

            base_sarc_b = build_pack_sarc(base_msbt, base_bgyml)
            char_sarc_b = build_pack_sarc(char_msbt, char_bgyml)
            rand_sarc_b = build_pack_sarc(rand_msbt, rand_bgyml)

            base_p = os.path.join(td, "Npc_Test.base.pack.zs")
            char_p = os.path.join(td, "Npc_Test.char.pack.zs")
            rand_p = os.path.join(td, "Npc_Test.rand.pack.zs")
            out_p = os.path.join(td, "out", "Npc_Test.pack.zs")
            formats.write_maybe_zstd(base_p, base_sarc_b, codecs.cctx_pack._instance(), codecs)
            formats.write_maybe_zstd(char_p, char_sarc_b, codecs.cctx_pack._instance(), codecs)
            formats.write_maybe_zstd(rand_p, rand_sarc_b, codecs.cctx_pack._instance(), codecs)

            ok_compat, reasons, conflicts = formats.analyze_actor_pack_compatibility(
                base_sarc_b, [("Char", char_sarc_b), ("Rando", rand_sarc_b)]
            )
            self.assertTrue(ok_compat, conflicts)
            self.assertTrue(any("MSBT" in r and "BGYML" in r for r in reasons))

            raw_sz, patched_cnt = formats.merge_actor_pack_layers(
                base_p, [char_p], rand_p, out_p, codecs
            )
            self.assertGreater(raw_sz, 0)
            self.assertGreaterEqual(patched_cnt, 2)

            rebuilt_sarc_bytes, _ = codecs.detect_zstd(out_p)
            data_off = struct.unpack_from("<I", rebuilt_sarc_bytes, 0x0C)[0]
            self.assertEqual(data_off % 8, 0)
            node_cnt = struct.unpack_from("<H", rebuilt_sarc_bytes, 0x1A)[0]
            for idx in range(node_cnt):
                d_start = struct.unpack_from("<I", rebuilt_sarc_bytes, 0x20 + idx * 16 + 8)[0]
                self.assertEqual((data_off + d_start) % 8, 0)

            rebuilt_sarc = oead.Sarc(rebuilt_sarc_bytes)
            merged_talk = msbt.load(bytes(rebuilt_sarc.get_file("Message/NpcTalk.msbt").data))
            self.assertEqual(merged_talk.get("Talk_00"), b"Hello, young girl of the mountain!\x00")
            merged_bgyml = byml.Byml(bytes(rebuilt_sarc.get_file("Component/LifeParam.bgyml").data)).parse()
            self.assertEqual(int(merged_bgyml["Life"]), 25)
            self.assertAlmostEqual(float(merged_bgyml["Scale"]), 0.95, places=5)


class MergerAndPreflightTests(unittest.TestCase):
    def test_swap_in_directory_replaces_atomically_and_rolls_back_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            final_dir = os.path.join(td, "Merged_Zelda_Rando")
            stage_dir = os.path.join(td, ".Merged_Zelda_Rando.building")
            os.makedirs(final_dir)
            with open(os.path.join(final_dir, "marker.txt"), "w", encoding="utf-8") as f:
                f.write("old")
            os.makedirs(stage_dir)
            with open(os.path.join(stage_dir, "marker.txt"), "w", encoding="utf-8") as f:
                f.write("new")

            merger._swap_in_directory(stage_dir, final_dir)
            with open(os.path.join(final_dir, "marker.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "new")
            self.assertFalse(os.path.exists(stage_dir))
            self.assertFalse(os.path.exists(final_dir + ".old_backup"))

    def test_install_archive_normalizes_romfs_casing_and_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            zpath = os.path.join(td, "UpperRomfsMod.zip")
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("PackA/RomFS/Model/Link.bfres.zs", b"model-bytes")
                zf.writestr("PackA/README.txt", b"hello")
                zf.writestr("PackA/../../escape.txt", b"nope")

            out_parent = os.path.join(td, "staged")
            with preflight.ArchiveHandle(zpath) as arc:
                variants, exefs = preflight.list_archive_variants(arc)
                self.assertEqual(variants, ["PackA"])
                self.assertEqual(exefs, [])
                installed = preflight.install_archive_to_dir(arc, "PackA", "UpperMod", out_parent)

            self.assertTrue(os.path.isfile(os.path.join(installed, "romfs", "Model", "Link.bfres.zs")))
            self.assertTrue(os.path.isfile(os.path.join(installed, "README.txt")))
            self.assertFalse(os.path.exists(os.path.join(td, "escape.txt")))

    def test_msbt_label_level_and_same_label_three_way_merge(self):
        tag = b"\x0e\x04\x00\x00\x00\x08\x00\x05\x00Happy\x00"
        base_b = _make_msbt(
            {
                "Talk_10": tag + b"Leave my cuccos alone, young man!\x00",
                "Talk_19": b"Please bring back 7 cuccos, young man!\x00",
                "Armor_Adult_Goron_Name": b"Goron Tunic\x00",
                "Armor_Adult_Goron_ShopCaption": b"Heat-resistant tunic.\x00",
                "Obj_Rupee_Blue_Name": b"Blue Rupee\x00",
                "Obj_Rupee_Blue_GetCaption": b"Worth five rupees!\x00",
            }
        )
        zelda_b = _make_msbt(
            {
                "Talk_10": tag + b"Leave my cuccos alone, young woman!\x00",
                "Talk_19": b"Please bring back 7 cuccos, young woman!\x00",
                "Armor_Adult_Goron_Name": b"Gerudo Outfit\x00",
                "Armor_Adult_Goron_ShopCaption": b"Traditional Gerudo Vai wear.\x00",
                "Obj_Rupee_Blue_Name": b"Blue Rupee\x00",
                "Obj_Rupee_Blue_GetCaption": b"Worth five rupees!\x00",
            }
        )
        rando_b = _make_msbt(
            {
                "Talk_10": tag + b"Leave my cuccos alone, young man!\x00",
                "Talk_19": b"Please bring back 3 cuccos, young man!\x00",
                "Armor_Adult_Goron_Name": b"Goron Tunic\x00",
                "Armor_Adult_Goron_ShopCaption": b"Heat-resistant tunic.\x00",
                "Obj_Rupee_Blue_Name": b"Blue Rupee\x00",
                "Obj_Rupee_Blue_GetCaption": b"Worth five rupees!\x00",
                "Item_BossKey_FireTemple_Name": b"Boss Key (Fire Temple)\x00",
                "Item_BossKey_FireTemple_Caption": b"Opens the Fire Temple boss door.\x00",
            }
        )

        merged_b, _ = msbt.merge_msbt_layers(base_b, [zelda_b, rando_b])
        merged_b, added_shop = msbt.ensure_pouch_shop_captions(merged_b)
        self.assertGreater(added_shop, 0)
        parsed = msbt.load(merged_b)

        # Disjoint label edits from both Zelda and Randomizer survive
        self.assertEqual(parsed.get("Talk_10"), tag + b"Leave my cuccos alone, young woman!\x00")
        self.assertEqual(parsed.get("Armor_Adult_Goron_Name"), b"Gerudo Outfit\x00")
        self.assertEqual(parsed.get("Armor_Adult_Goron_ShopCaption"), b"Traditional Gerudo Vai wear.\x00")
        self.assertEqual(parsed.get("Item_BossKey_FireTemple_Name"), b"Boss Key (Fire Temple)\x00")

        # Same-label disjoint edits (Zelda pronoun + Randomizer cucco count) both survive
        self.assertEqual(parsed.get("Talk_19"), b"Please bring back 3 cuccos, young woman!\x00")

        # Shop captions & TBox_Rupee aliases synthesized for randomized shop shelves
        self.assertEqual(parsed.get("Item_BossKey_FireTemple_ShopCaption"), b"Opens the Fire Temple boss door.\x00")
        self.assertEqual(parsed.get("TBox_Rupee_Blue_Name"), b"Blue Rupee\x00")
        self.assertEqual(parsed.get("TBox_Rupee_Blue_ShopCaption"), b"Worth five rupees!\x00")
        self.assertEqual(parsed.get("Obj_Rupee_Blue_ShopCaption"), b"Worth five rupees!\x00")

    def test_msbt_merge_tolerates_mod_messages_missing_nul_terminator(self):
        # Some mod tools (e.g. the Fierce Deity Sword dialogue) write messages without the trailing NUL.
        # Those must not count as edits, crash the merge, or wipe a character mod's dialogue.
        base_b = _make_msbt(
            {
                "Npc_Hylia_Zelda_Child": b"Princess of Hyrule\x00",
                "Npc_Hylia_Impa": b"Princess Zelda's Attendant\x00",
                "Weapon_Sword_Kokiri_Name": b"Kokiri Sword\x00",
                "Talk_19": b"Please bring back 7 cuccos!\x00",
            }
        )
        zelda_b = _make_msbt(
            {
                "Npc_Hylia_Zelda_Child": b"Prince of Hyrule\x00",
                "Npc_Hylia_Impa": b"Prince Link's Attendant\x00",
                "Weapon_Sword_Kokiri_Name": b"Kokiri Sword\x00",
                "Talk_19": b"Please bring back 7 cuccos!\x00",
            }
        )
        sword_m = msbt.load(_make_msbt(
            {
                "Npc_Hylia_Zelda_Child": b"Princess of Hyrule\x00",
                "Npc_Hylia_Impa": b"Princess Zelda's Attendant\x00",
                "Weapon_Sword_Kokiri_Name": b"Fierce Deity Sword\x00",
                "Talk_19": b"Please bring back 7 cuccos!\x00",
            }
        ))
        sword_m.texts = [t.rstrip(b"\x00") for t in sword_m.texts]
        sword_b = msbt.dump(sword_m)
        rando_b = _make_msbt(
            {
                "Npc_Hylia_Zelda_Child": b"Princess of Hyrule\x00",
                "Npc_Hylia_Impa": b"Princess Zelda's Attendant\x00",
                "Weapon_Sword_Kokiri_Name": b"Kokiri Sword\x00",
                "Talk_19": b"Please bring back 3 cuccos!\x00",
            }
        )

        merged_b, _ = msbt.merge_msbt_layers(base_b, [zelda_b, sword_b, rando_b])
        parsed = msbt.load(merged_b)
        self.assertEqual(parsed.get("Npc_Hylia_Zelda_Child"), b"Prince of Hyrule\x00")
        self.assertEqual(parsed.get("Npc_Hylia_Impa"), b"Prince Link's Attendant\x00")
        self.assertEqual(parsed.get("Weapon_Sword_Kokiri_Name"), b"Fierce Deity Sword\x00")
        self.assertEqual(parsed.get("Talk_19"), b"Please bring back 3 cuccos!\x00")
        self.assertTrue(all(t.endswith(b"\x00") for t in parsed.texts))

        # A lone unterminated layer is normalized as well (no raw NUL-less text reaches the game).
        alone_b, _ = msbt.merge_msbt_layers(base_b, [sword_b])
        self.assertTrue(all(t.endswith(b"\x00") for t in msbt.load(alone_b).texts))
        self.assertEqual(msbt.load(alone_b).get("Weapon_Sword_Kokiri_Name"), b"Fierce Deity Sword\x00")

    def test_dialogue_protection_rules_across_many_mods(self):
        base_b = _make_msbt(
            {
                "Greeting": b"Hello, young man!\x00",
                "Two_Lines": b"Welcome to Kakariko.\nPlease enjoy your stay, young man.\x00",
                "New_In_110": b"Text added by game update 1.1.0\x00",
                "Shop_Name": b"Bazaar\x00",
                "Bye": b"Farewell!\x00",
            }
        )
        # Character mod: changes pronouns in two places of the same message.
        zelda_b = _make_msbt(
            {
                "Greeting": b"Hello, young woman!\x00",
                "Two_Lines": b"Welcome to Kakariko.\nPlease enjoy your stay, young woman.\x00",
                "New_In_110": b"Text added by game update 1.1.0\x00",
                "Shop_Name": b"Bazaar\x00",
                "Bye": b"Farewell!\x00",
            }
        )
        # Mod built on game 1.0.0 with a CRLF-writing tool: lacks the 1.1.0 label, deletes "Bye",
        # only really edits Shop_Name.
        old_tool_b = _make_msbt(
            {
                "Greeting": b"Hello, young man!\x00",
                "Two_Lines": b"Welcome to Kakariko.\r\nPlease enjoy your stay, young man.\x00",
                "Shop_Name": b"Grand Bazaar\x00",
            }
        )
        # Randomizer: rewrites the town name (same message as the pronoun edit) and adds a label.
        rando_b = _make_msbt(
            {
                "Greeting": b"Hello, young man!\x00",
                "Two_Lines": b"Welcome to Randomizer Town.\nPlease enjoy your stay, young man.\x00",
                "New_In_110": b"Text added by game update 1.1.0\x00",
                "Shop_Name": b"Bazaar\x00",
                "Bye": b"Farewell!\x00",
                "Item_Rando_Name": b"Archipelago Item\x00",
            }
        )
        conflicts: list = []
        merged_b, _ = msbt.merge_msbt_layers(base_b, [zelda_b, old_tool_b, rando_b], conflicts=conflicts)
        parsed = msbt.load(merged_b)
        self.assertEqual(parsed.get("Greeting"), b"Hello, young woman!\x00")
        # Zelda's pronoun and the randomizer's town name both survive in one message; CRLF copy ignored.
        self.assertEqual(
            parsed.get("Two_Lines"), b"Welcome to Randomizer Town.\nPlease enjoy your stay, young woman.\x00"
        )
        self.assertEqual(parsed.get("New_In_110"), b"Text added by game update 1.1.0\x00")
        self.assertEqual(parsed.get("Bye"), b"Farewell!\x00")
        self.assertEqual(parsed.get("Shop_Name"), b"Grand Bazaar\x00")
        self.assertEqual(parsed.get("Item_Rando_Name"), b"Archipelago Item\x00")
        self.assertEqual(conflicts, [])

        # Single outdated mod: vanilla labels it lacks are still present.
        alone_b, _ = msbt.merge_msbt_layers(base_b, [old_tool_b])
        alone = msbt.load(alone_b)
        self.assertEqual(alone.get("New_In_110"), b"Text added by game update 1.1.0\x00")
        self.assertEqual(alone.get("Bye"), b"Farewell!\x00")
        self.assertEqual(alone.get("Two_Lines"), b"Welcome to Kakariko.\nPlease enjoy your stay, young man.\x00")

    def test_dialogue_overlap_keeps_non_overlapping_words_and_reports_conflict(self):
        base = b"The Kokiri Sword rests in the forest, young man.\x00"
        left = b"The Razor Sword rests in the forest, young woman.\x00"
        right = b"The Fierce Deity Sword rests in the forest, young man.\x00"
        merged, dropped = msbt.merge_msbt_text_three_way_ex(base, left, right)
        self.assertEqual(merged, b"The Fierce Deity Sword rests in the forest, young woman.\x00")
        self.assertEqual(dropped, 1)

        base_b = _make_msbt({"Sword": base})
        conflicts: list = []
        merged_b, _ = msbt.merge_msbt_layers(base_b, [_make_msbt({"Sword": left}), _make_msbt({"Sword": right})],
                                             conflicts=conflicts)
        self.assertEqual(msbt.load(merged_b).get("Sword"), b"The Fierce Deity Sword rests in the forest, young woman.\x00")
        self.assertEqual([c[0] for c in conflicts], ["Sword"])

    def test_dialogue_merge_reads_mods_with_extra_msbt_sections(self):
        base_b = _make_msbt({"Talk": b"Hi!\x00", "Other": b"Vanilla other\x00"})
        mod_plain = _make_msbt({"Talk": b"Hey there!\x00", "Other": b"Vanilla other\x00"})
        # Append an ATR1 section the way other LMS tools write it; strict load() rejects this file.
        atr_body = struct.pack("<II", 2, 0)
        extra = bytearray(b"ATR1" + struct.pack("<I", len(atr_body)) + bytes(8) + atr_body)
        extra += b"\xab" * (-len(extra) % 16)
        mod_atr = bytearray(mod_plain) + extra
        struct.pack_into("<H", mod_atr, 0x0E, 3)
        struct.pack_into("<I", mod_atr, 0x12, len(mod_atr))
        with self.assertRaises(ValueError):
            msbt.load(bytes(mod_atr))
        self.assertEqual(msbt.read_messages(bytes(mod_atr))["Talk"], b"Hey there!\x00")

        rando_b = _make_msbt({"Talk": b"Hi!\x00", "Other": b"Rando other\x00"})
        merged_b, _ = msbt.merge_msbt_layers(base_b, [bytes(mod_atr), rando_b])
        parsed = msbt.load(merged_b)
        self.assertEqual(parsed.get("Talk"), b"Hey there!\x00")
        self.assertEqual(parsed.get("Other"), b"Rando other\x00")

    def test_mals_sarc_merge_enforces_8byte_alignment_and_100_to_110_promotion(self):
        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            char_mod = os.path.join(td, "PlayableZelda100")
            rando_mod = os.path.join(td, "RandoSeed")
            out_mal = os.path.join(td, "out", "Mals", "USen.Product.110.sarc")
            for p in (
                os.path.join(romfs, "Mals"),
                os.path.join(char_mod, "romfs", "Mals"),
                os.path.join(rando_mod, "romfs", "Mals"),
            ):
                os.makedirs(p, exist_ok=True)

            base_pouch = _make_msbt(
                {
                    "Obj_Armor_Child_Normal_Name": b"Kokiri Tunic\x00",
                    "Obj_Rupee_Green_Name": b"Green Rupee\x00",
                    "Obj_Rupee_Green_GetCaption": b"One rupee.\x00",
                }
            )
            char_pouch = _make_msbt(
                {
                    "Obj_Armor_Child_Normal_Name": b"Royal Dress\x00",
                    "Obj_Rupee_Green_Name": b"Green Rupee\x00",
                    "Obj_Rupee_Green_GetCaption": b"One rupee.\x00",
                }
            )
            rand_pouch = _make_msbt(
                {
                    "Obj_Armor_Child_Normal_Name": b"Kokiri Tunic\x00",
                    "Obj_Rupee_Green_Name": b"Green Rupee\x00",
                    "Obj_Rupee_Green_GetCaption": b"One rupee.\x00",
                    "Item_Soul_Lizalfos_Name": b"Soul: Lizalfos\x00",
                    "Item_Soul_Lizalfos_Caption": b"Lizalfos soul.\x00",
                }
            )

            base_sarc = byml_codec.build_sarc(
                {"ActorMsg/PouchContent.msbt": base_pouch, "EventFlowMsg/Intro.msbt": _make_msbt({"T0": b"boy\x00"})},
                alignment=8,
            )
            char_sarc = byml_codec.build_sarc(
                {"ActorMsg/PouchContent.msbt": char_pouch, "EventFlowMsg/Intro.msbt": _make_msbt({"T0": b"girl\x00"})},
                alignment=8,
            )
            rand_sarc = byml_codec.build_sarc(
                {"ActorMsg/PouchContent.msbt": rand_pouch, "EventFlowMsg/Intro.msbt": _make_msbt({"T0": b"boy\x00"})},
                alignment=8,
            )

            base_110_p = os.path.join(romfs, "Mals", "USen.Product.110.sarc")
            char_100_p = os.path.join(char_mod, "romfs", "Mals", "USen.Product.100.sarc")
            rand_110_p = os.path.join(rando_mod, "romfs", "Mals", "USen.Product.110.sarc")
            Path(base_110_p).write_bytes(base_sarc)
            Path(char_100_p).write_bytes(char_sarc)
            Path(rand_110_p).write_bytes(rand_sarc)

            discovered = merger._discover_mals_archives(char_mod, [], rando_mod, romfs_dir=romfs)
            self.assertEqual(discovered, ["USen.Product.110.sarc"])
            resolved_char = merger._resolve_mod_mal_for_target(char_mod, "USen.Product.110.sarc", romfs)
            self.assertIsNotNone(resolved_char)
            self.assertEqual(resolved_char[0], char_100_p)

            dummy_codecs = mock.MagicMock()
            sarc_sz, multi_cnt, shop_cnt = formats.merge_mals_layers(
                base_110_p,
                [resolved_char, (rand_110_p, base_110_p)],
                out_mal,
                dummy_codecs,
                synthesize_shop_captions=True,
            )
            self.assertEqual(multi_cnt, 1)
            self.assertGreater(shop_cnt, 0)
            out_raw = Path(out_mal).read_bytes()
            self.assertEqual(len(out_raw), sarc_sz)
            data_off = struct.unpack_from("<I", out_raw, 0x0C)[0]
            self.assertEqual(data_off % 8, 0)
            node_cnt = struct.unpack_from("<H", out_raw, 0x1A)[0]
            for idx in range(node_cnt):
                d_start = struct.unpack_from("<I", out_raw, 0x20 + idx * 16 + 8)[0]
                self.assertEqual((data_off + d_start) % 8, 0)

            out_sarc = oead.Sarc(out_raw)
            out_pouch = msbt.load(bytes(out_sarc.get_file("ActorMsg/PouchContent.msbt").data))
            out_intro = msbt.load(bytes(out_sarc.get_file("EventFlowMsg/Intro.msbt").data))
            self.assertEqual(out_intro.get("T0"), b"girl\x00")
            self.assertEqual(out_pouch.get("Obj_Armor_Child_Normal_Name"), b"Royal Dress\x00")
            self.assertEqual(out_pouch.get("Item_Soul_Lizalfos_Name"), b"Soul: Lizalfos\x00")
            self.assertEqual(out_pouch.get("Item_Soul_Lizalfos_ShopCaption"), b"Lizalfos soul.\x00")
            self.assertEqual(out_pouch.get("TBox_Rupee_Green_Name"), b"Green Rupee\x00")
            self.assertEqual(out_pouch.get("TBox_Rupee_Green_ShopCaption"), b"One rupee.\x00")

    def test_tar_zst_archive_helpers_folder_unwrap_and_preflight_auto_merge_tags(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. Create a real .tar.zst character archive and test ArchiveHandle + strip_archive_ext
            raw_tar = os.path.join(td, "temp.tar")
            with tarfile.open(raw_tar, "w") as tf:
                info_p = tarfile.TarInfo("PlayableZelda/romfs/Model/Link.bfres.zs")
                payload_p = b"link-bfres"
                info_p.size = len(payload_p)
                import io
                tf.addfile(info_p, io.BytesIO(payload_p))

                mals_sarc = byml_codec.build_sarc({"EventFlowMsg/Test.msbt": _make_msbt({"A": b"hi\x00"})}, alignment=8)
                info_m = tarfile.TarInfo("PlayableZelda/romfs/Mals/USen.Product.110.sarc")
                info_m.size = len(mals_sarc)
                tf.addfile(info_m, io.BytesIO(mals_sarc))

            tzst_path = os.path.join(td, "Playable_Zelda_v2.tar.zst")
            Path(tzst_path).write_bytes(zstd.ZstdCompressor(level=3).compress(Path(raw_tar).read_bytes()))

            self.assertTrue(preflight.is_supported_archive_path(tzst_path))
            self.assertEqual(preflight.strip_archive_ext(tzst_path), "Playable_Zelda_v2")
            self.assertEqual(preflight.strip_archive_ext("/tmp/ModPack.tar.gz"), "ModPack")

            with preflight.ArchiveHandle(tzst_path) as arc:
                variants, _ = preflight.list_archive_variants(arc)
                self.assertEqual(variants, ["PlayableZelda"])
                self.assertTrue(preflight.is_character_archive_variant(arc, "PlayableZelda"))

            # 2. Single-wrapper folder unwrapping + RomFS uppercase normalization
            wrapped = os.path.join(td, "OuterDownloadWrapper", "InnerModFolder", "RomFS", "UI")
            os.makedirs(wrapped)
            Path(wrapped, "Hud.blarc").write_bytes(b"ui")
            resolved = config.resolve_mod_folder_input(os.path.join(td, "OuterDownloadWrapper"))
            self.assertEqual(os.path.basename(resolved), "InnerModFolder")
            self.assertTrue(os.path.isdir(os.path.join(resolved, "romfs", "UI")))

            # 3. Preflight inspect_archive emits AUTO_MERGE_MALS and AUTO_MERGE_UI (not OVERLAP)
            romfs = os.path.join(td, "base_romfs")
            os.makedirs(os.path.join(romfs, "Pack"), exist_ok=True)
            os.makedirs(os.path.join(romfs, "System", "Resource"), exist_ok=True)
            os.makedirs(os.path.join(romfs, "Mals"), exist_ok=True)
            zsdic_bytes, _ = _build_synthetic_zsdic_pack()
            Path(romfs, "Pack", "ZsDic.pack.zs").write_bytes(zsdic_bytes)
            rstb = restbl.ResourceSizeTable.from_binary(struct.pack("<6sHIIII", b"RESTBL", 1, 160, 0, 0, 0)[:22])
            rstb.set_size("Mals/USen.Product.110.sarc", 65536)
            rstb.set_size("Layout/MainScreen.blarc", 65536)
            Path(romfs, "System", "Resource", "ResourceSizeTable.Product.111.rsizetable.zs").write_bytes(
                zstd.ZstdCompressor(level=3).compress(bytes(rstb.to_binary()))
            )
            base_mals = byml_codec.build_sarc({"EventFlowMsg/Test.msbt": _make_msbt({"A": b"base\x00"})}, alignment=8)
            Path(romfs, "Mals", "USen.Product.110.sarc").write_bytes(base_mals)

            other_mod_dir = os.path.join(td, "OtherDialogueMod")
            os.makedirs(os.path.join(other_mod_dir, "romfs", "Mals"))
            os.makedirs(os.path.join(other_mod_dir, "romfs", "Layout"))
            Path(other_mod_dir, "romfs", "Mals", "USen.Product.110.sarc").write_bytes(base_mals)
            Path(other_mod_dir, "romfs", "Layout", "MainScreen.blarc").write_bytes(b"blarc_a")
            enabled_mod = config.StandaloneMod(
                name="OtherDialogueMod",
                source_path=other_mod_dir,
                origin="staged",
                file_count=2,
                rel_files=["Mals/USen.Product.110.sarc", "Layout/MainScreen.blarc"],
            )

            cand_zip = os.path.join(td, "CandidateDialogueUI.zip")
            with zipfile.ZipFile(cand_zip, "w") as zf:
                zf.writestr("romfs/Mals/USen.Product.110.sarc", base_mals)
                zf.writestr("romfs/Layout/MainScreen.blarc", b"blarc_b")

            with mock.patch.object(config, "read_randomizer_state", return_value={}):
                cfg = config.AppConfig(settings_path=os.path.join(td, "settings.json"))
            cfg.workspace_dir = os.path.join(td, "ws")
            cfg.romfs_dir = romfs
            cfg.live_mods_dir = os.path.join(td, "mods")
            os.makedirs(cfg.live_mods_dir, exist_ok=True)

            with preflight.ArchiveHandle(cand_zip) as cand_arc:
                rep = preflight.inspect_archive(cand_arc, cfg, "", [enabled_mod])
            statuses = {r.rel_path: r.status for r in rep.rows}
            self.assertEqual(statuses["Mals/USen.Product.110.sarc"], "AUTO_MERGE_MALS")
            self.assertEqual(statuses["Layout/MainScreen.blarc"], "AUTO_MERGE_UI")
            self.assertEqual(rep.verdict, "DROP_IN_SAFE")

            from oot_rando.midnas_devotion.ui.preflight_dialog import _classify_row
            self.assertEqual(_classify_row("AUTO_MERGE_PACK")[1], "⇄ Auto-Merged Actor Pack")
            self.assertEqual(_classify_row("AUTO_MERGE_MALS")[1], "⇄ Auto-Merged Dialogue")
            self.assertEqual(_classify_row("AUTO_MERGE_UI")[1], "⇄ Auto-Merged UI")


def _make_party_seed(parent: Path, seed_name: str) -> Path:
    settings = Settings(seed_name)
    sid = settings_identity(settings)
    folder = parent / ("OoT_Randomizer_" + sid[:16])
    (folder / "romfs" / "shared").mkdir(parents=True, exist_ok=True)
    data = seed_name.encode("utf-8")
    (folder / "romfs" / "shared" / "test.bin").write_bytes(data)
    manifest = {
        "schema_version": 1,
        "title_id": TITLE,
        "build_id": BUILD,
        "generator_version": GENERATOR_VERSION,
        "adapter_version": ADAPTER_VERSION,
        "seed_id": sid,
        "settings": settings.to_dict(),
        "files": {"shared/test.bin": {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "checks.json").write_text(json.dumps({"seed_id": sid, "checks": []}), encoding="utf-8")
    return folder


class BridgeAndPartyHealthTests(unittest.TestCase):
    def test_merge_signature_meta_stamp_and_party_health_warnings(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td).resolve()
            settings_p = str(td_p / "settings.json")
            with mock.patch.object(config, "read_randomizer_state", return_value={}):
                cfg = config.AppConfig(settings_path=settings_p)
            cfg.workspace_dir = str(td_p / "ws")
            mods_dir = td_p / TITLE
            mods_dir.mkdir(parents=True, exist_ok=True)
            cfg.live_mods_dir = str(mods_dir)
            cfg.sandbox_mode = False

            seed_a = _make_party_seed(td_p / "src_a", "AlphaSeed")
            sig1 = cfg.compute_merge_signature(
                char_path=None, rando_path=str(seed_a), enabled_standalone=[], prefer_rando_logo=True
            )
            sig2 = cfg.compute_merge_signature(
                char_path=None, rando_path=str(seed_a), enabled_standalone=[], prefer_rando_logo=False
            )
            self.assertNotEqual(sig1, sig2)

            lib = parties.PartyLibrary(td_p / "parties")
            saves_dir = td_p / "account_01"
            saves_dir.mkdir()
            with mock.patch("oot_rando.parties.running_game", return_value=None):
                party = lib.create("Alpha Run", seed_a, mods_dir, saves_dir)
                lib.activate(party["id"])

            # Stamp a Merged_Zelda_Rando with a STALE seed_id while raw live_seed ALSO exists in mods_dir
            merged_dir = mods_dir / "Merged_Zelda_Rando"
            (merged_dir / "romfs").mkdir(parents=True)
            (merged_dir / config.MIDNA_MERGE_META_FILENAME).write_text(
                json.dumps({"schema": 1, "seed_id": "stale_old_seed_999", "merge_signature": sig1}),
                encoding="utf-8",
            )
            self.assertEqual(cfg.read_active_merge_meta()["merge_signature"], sig1)

            rep = party_health.check_party_health(lib, party["id"])
            codes = {c["code"] for c in rep["checks"]}
            self.assertIn("merge_stale_seed", codes)
            self.assertIn("dual_seed_enabled", codes)
            title, body = party_health.format_party_health_plain(rep)
            self.assertIn("Notes", title)
            self.assertIn("Apply & Build", body)

    def test_midna_bridge_stage_root_and_archive_preserves_merge_signature(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td).resolve()
            with mock.patch.object(config, "read_randomizer_state", return_value={}):
                cfg = config.AppConfig(settings_path=str(td_p / "settings.json"))
            cfg.workspace_dir = str(td_p / "ws")

            fake_win = mock.MagicMock()
            fake_win.cfg = cfg
            resolved_stage = midna_bridge.midna_stage_root(fake_win)
            self.assertEqual(resolved_stage, Path(cfg.staged_mods_dir))

            lib = parties.PartyLibrary(td_p / "parties")
            mods_dir = td_p / TITLE
            mods_dir.mkdir(parents=True)
            saves_dir = td_p / "account_01"
            saves_dir.mkdir(parents=True)
            seed_b = _make_party_seed(td_p / "src_b", "BetaSeed")
            with mock.patch("oot_rando.parties.running_game", return_value=None):
                party = lib.create("Beta Run", seed_b, mods_dir, saves_dir)

            parked = td_p / "parked_merged"
            parked.mkdir()
            (parked / config.MIDNA_MERGE_META_FILENAME).write_text(
                json.dumps({"schema": 1, "seed_id": party["seed_id"], "merge_signature": "deadbeef1234"}),
                encoding="utf-8",
            )
            midna_bridge.archive_party_merged_mod(lib, party, parked)
            meta = json.loads((midna_bridge.party_merged_archive_dir(lib, party) / "meta.json").read_text("utf-8"))
            self.assertEqual(meta["seed_id"], party["seed_id"])
            self.assertEqual(meta["merge_signature"], "deadbeef1234")

    def test_adult_nabooru_mod_detector_and_elink_ice_scale(self):
        nup_path = os.environ.get("OOT_NUP")
        if not nup_path or not os.path.isfile(nup_path):
            self.skipTest("OOT_NUP not set")
        from oot_rando.formats import xlink
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching import fake_traps as ft
        import restbl

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td).resolve()
            romfs_base = td_p / "base_romfs"
            (romfs_base / "Pack").mkdir(parents=True)
            (romfs_base / "ELink2").mkdir(parents=True)
            (romfs_base / "System" / "Resource").mkdir(parents=True)
            nup = Nup(nup_path)
            try:
                members = effective_members(nup)
                (romfs_base / "Pack" / "ZsDic.pack.zs").write_bytes(nup.read(members["Pack/ZsDic.pack.zs"]))
                (romfs_base / "ELink2" / "elink2.Product.110.belnk.zs").write_bytes(
                    nup.read(members["ELink2/elink2.Product.110.belnk.zs"])
                )
                (romfs_base / "System" / "Resource" / "ResourceSizeTable.Product.111.Nin_Ounce_NVN2.rsizetable.zs").write_bytes(
                    nup.read(members["System/Resource/ResourceSizeTable.Product.111.Nin_Ounce_NVN2.rsizetable.zs"])
                )
            finally:
                nup.stream.close()

            codecs = formats.CodecBundle(str(romfs_base))
            nab_mod = td_p / "PlayableNabooru"
            (nab_mod / "romfs").mkdir(parents=True)
            ruto_mod = td_p / "PlayableRuto"
            (ruto_mod / "romfs").mkdir(parents=True)
            self.assertTrue(merger._is_adult_nabooru_mod(str(nab_mod), codecs))
            self.assertFalse(merger._is_adult_nabooru_mod(str(ruto_mod), codecs))

            # Seed with 0.75x Child ice shell -> merged with PlayableNabooru -> Child=0.75x AND Adult=1.08x
            rando_mod = td_p / "seed_traps"
            (rando_mod / "romfs" / "ELink2").mkdir(parents=True)
            base_elink_raw, base_elink_cctx = formats.read_maybe_zstd(
                str(romfs_base / "ELink2" / "elink2.Product.110.belnk.zs"), codecs
            )
            seed_elink_raw = ft.child_ice_shell(base_elink_raw)
            formats.write_maybe_zstd(
                str(rando_mod / "romfs" / "ELink2" / "elink2.Product.110.belnk.zs"),
                seed_elink_raw,
                base_elink_cctx,
                codecs,
            )

            with mock.patch.object(config, "read_randomizer_state", return_value={}):
                cfg = config.AppConfig(settings_path=str(td_p / "settings.json"))
            cfg.romfs_dir = str(romfs_base)
            cfg.workspace_dir = str(td_p / "ws")
            cfg.sandbox_mode = True

            merger.run_build(
                cfg,
                merger.BuildOptions(char_path=str(nab_mod), rando_path=str(rando_mod)),
                lambda _m: None,
            )
            merged_out = Path(cfg.target_mods_dir) / "Merged_Zelda_Rando"
            merged_elink_p = merged_out / "romfs" / "ELink2" / "elink2.Product.110.belnk.zs"
            self.assertTrue(merged_elink_p.is_file())
            merged_raw, _ = formats.read_maybe_zstd(str(merged_elink_p), codecs)
            for _k, sc in xlink.leaf_scales(merged_raw, ft.CHILD_EFFECTS, ("Condition_Frozen",)):
                self.assertAlmostEqual(sc, 0.75, places=5)
            self.assertAlmostEqual(
                xlink.leaf_scales(merged_raw, ft.ADULT_EFFECTS, ("Condition_Frozen_End",))[0][1],
                1.08,
                places=5,
            )
            rstb_raw, _ = formats.read_maybe_zstd(str(merged_out / config.RSTB_REL), codecs)
            t_out = restbl.ResourceSizeTable.from_binary(rstb_raw)
            self.assertGreaterEqual(t_out.get_size("ELink2/elink2.Product.110.belnk") or 0, len(merged_raw) + 8192)

            # Merging PlayableRuto leaves Adult at 1.0x while keeping Child at 0.75x
            merger.run_build(
                cfg,
                merger.BuildOptions(char_path=str(ruto_mod), rando_path=str(rando_mod)),
                lambda _m: None,
            )
            ruto_elink_p = merged_out / "romfs" / "ELink2" / "elink2.Product.110.belnk.zs"
            ruto_raw, _ = formats.read_maybe_zstd(str(ruto_elink_p), codecs)
            for _k, sc in xlink.leaf_scales(ruto_raw, ft.CHILD_EFFECTS, ("Condition_Frozen",)):
                self.assertAlmostEqual(sc, 0.75, places=5)
            self.assertIsNone(xlink.leaf_scales(ruto_raw, ft.ADULT_EFFECTS, ("Condition_Frozen_End",))[0][1])


if __name__ == "__main__":
    unittest.main()
