"""Comprehensive Longshot 4.0.0 + Midna Thin Overlay + HOS_CONTROL integration tests."""
from __future__ import annotations

import _src_path  # noqa: F401
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import tomllib
import unittest
from unittest import mock
import zipfile
import zstandard as zstd

import byml
import oead
import restbl

from oot_rando import longshot_v4, parties, party_health, pc_port, updater
from oot_rando.formats import byml_codec, msbt
from oot_rando.gui_qt import state as qt_state
from oot_rando.midnas_devotion.core import config as midna_config, formats as midna_formats, merger as midna_merger, preflight as midna_preflight
from oot_rando.patching.randomize_kokiri import BUILD, TITLE
from oot_rando.randomizer.artifact import read_artifact
from oot_rando.randomizer.randomizer_core import ADAPTER_VERSION, GENERATOR_VERSION, Settings, settings_identity
from oot_rando.tracker import hos_control, live_memory, party_save_data, turbo_a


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


def _build_synthetic_zsdic_pack() -> bytes:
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
    return zstd.ZstdCompressor(level=3).compress(sarc_raw)


def _make_bars_blob(tracks: list[tuple[int, str, bytes]]) -> bytes:
    entries = {}
    for crc, name, wave in tracks:
        name_padded = name.encode("utf-8") + b"\x00"
        while len(name_padded) % 4 != 0:
            name_padded += b"\x00"
        amta = b"AMTA" + b"\xff\xfe\x00\x04" + struct.pack("<I", 12 + len(name_padded)) + name_padded
        entries[crc] = midna_formats.BarsEntry(crc=crc, amta=amta, asset=wave)
    return midna_formats.build_bars(midna_formats.BarsArchive(version=0x0101, bom=0xFEFF, entries=entries))


def _make_valid_seed(parent_dir: Path, seed_name: str, extra_romfs_files: dict[str, bytes] | None = None) -> Path:
    settings = Settings(seed_name)
    identity = settings_identity(settings)
    folder = parent_dir / f"OoT_Randomizer_{identity[:16]}"
    (folder / "romfs").mkdir(parents=True, exist_ok=True)
    files_map: dict[str, dict[str, object]] = {}
    all_files = {"System/seed_marker.bin": seed_name.encode("utf-8")}
    if extra_romfs_files:
        all_files.update(extra_romfs_files)
    for rel, payload in sorted(all_files.items()):
        p = folder / "romfs" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(payload)
        files_map[rel] = {"size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    tracking_raw = json.dumps(
        {"schema_version": 1, "seed_id": identity, "seed_marker": 123456789, "checks": {}, "inventory": []},
        indent=2,
    ).encode("utf-8")
    (folder / "tracking.json").write_bytes(tracking_raw)
    manifest = {
        "schema_version": 1,
        "title_id": TITLE,
        "build_id": BUILD,
        "generator_version": GENERATOR_VERSION,
        "adapter_version": ADAPTER_VERSION,
        "seed_id": identity,
        "settings": settings.to_dict(),
        "tracking": {"sha256": hashlib.sha256(tracking_raw).hexdigest()},
        "files": files_map,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (folder / "checks.json").write_text(json.dumps({"seed_id": identity, "checks": []}), encoding="utf-8")
    return folder


def _setup_v4_launcher_tree(root: Path) -> tuple[Path, Path, Path]:
    """Create `<root>/versions/4.0.0/` + `<root>/profiles/default/` matching Longshot 4.0.0."""
    ver_dir = root / "versions" / "4.0.0"
    build_dir = ver_dir / "builds" / "111-abcd"
    (build_dir / "data").mkdir(parents=True, exist_ok=True)
    (build_dir / "data" / "image.bin").write_bytes(b"IMG4")
    game_bin = build_dir / ("longshot-game.exe" if os.name == "nt" else "longshot-game")
    game_bin.write_bytes(b"#!/bin/sh\nexit 1\n")
    (build_dir / "longshot_build.json").write_text(
        json.dumps({"version": "4.0.0", "features": ["profile", "settings_folder", "mods"]}),
        encoding="utf-8",
    )
    builder_bin = ver_dir / ("Longshot.exe" if os.name == "nt" else "Longshot")
    builder_bin.write_bytes(b"#!/bin/sh\nexit 0\n")
    if os.name != "nt":
        os.chmod(builder_bin, 0o755)
        os.chmod(game_bin, 0o755)

    prof_dir = root / "profiles" / "default"
    (prof_dir / "mods").mkdir(parents=True, exist_ok=True)
    (prof_dir / "saves" / "save" / longshot_v4.DEFAULT_ACCOUNT_UID).mkdir(parents=True, exist_ok=True)
    (prof_dir / "saves" / "save-work" / longshot_v4.DEFAULT_ACCOUNT_UID).mkdir(parents=True, exist_ok=True)
    (prof_dir / "settings").mkdir(parents=True, exist_ok=True)
    (prof_dir / "profile.json").write_text(
        json.dumps(
            {
                "v": 1,
                "name": "Default",
                "version": "4.0.0",
                "impshot": {"party_id": "keep-me", "companion": True},
                "upscalers": ["dlss"],
                "mods": [
                    {"id": "source/hd_pack", "version": "1.2.0", "hash": "deadbeef", "on": True},
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return root, builder_bin, prof_dir


# ---------------------------------------------------------------------------
# 1. Updater Fork Self-Overwrite Protection
# ---------------------------------------------------------------------------

class UpdaterGuardTests(unittest.TestCase):
    def test_upstream_self_update_blocked_by_default_even_when_frozen(self):
        self.assertTrue(updater.is_upstream_self_update_blocked("Mozencaz/OotrR"))
        self.assertFalse(updater.is_upstream_self_update_blocked("Araragi/ImpShot-OotrR"))
        with mock.patch.object(updater, "FROZEN", True):
            self.assertFalse(updater.can_self_update("Mozencaz/OotrR"))
            self.assertTrue(updater.can_self_update("Araragi/ImpShot-OotrR"))
            rel = updater.Release("v9.9.9", "https://example.invalid", "", "a.tar.gz", "u", "s", "sig")
            with self.assertRaises(updater.UpdateError) as ctx:
                updater.install(rel, repository="Mozencaz/OotrR")
            self.assertIn("Mozencaz/OotrR", str(ctx.exception))


# ---------------------------------------------------------------------------
# 2. Longshot 4.0.0 Manifests, Locks, In-Place Profile, Launch & 50-Slot Saves
# ---------------------------------------------------------------------------

class LongshotV4PrimitivesTests(unittest.TestCase):
    def test_strict_mod_id_and_mod_toml_schema(self):
        self.assertEqual(longshot_v4.make_mod_id("OoT_Randomizer_a1b2--c3!", owner="local"), "local/oot_randomizer_a1b2_c3")
        self.assertFalse(longshot_v4.is_valid_mod_id("longshot/system_mod"))
        self.assertFalse(longshot_v4.is_valid_mod_id("system/cheats"))
        self.assertFalse(longshot_v4.is_valid_mod_id("Local/BadCaps"))
        self.assertFalse(longshot_v4.is_valid_mod_id("local/bad--double"))
        self.assertTrue(longshot_v4.is_valid_mod_id(longshot_v4.MIDNA_COMPAT_OVERLAY_ID))

        toml_txt = longshot_v4.format_mod_toml(
            mod_id=longshot_v4.MIDNA_COMPAT_OVERLAY_ID,
            name="Midna Compatibility Overlay",
            version="4.0-rc1",
            order="last",
        )
        self.assertTrue(toml_txt.startswith(f"#:schema {longshot_v4.MOD_SCHEMA_URL}\n"))
        parsed = tomllib.loads(toml_txt)
        self.assertEqual(parsed["id"], "impshot/zz_midna_compat_overlay")
        self.assertEqual(parsed["version"], "4.0.1")
        self.assertEqual(parsed["order"], "last")
        self.assertNotIn("api", parsed)

    def test_in_place_profile_write_preserves_inode_and_unknown_keys_and_edit_lock(self):
        with tempfile.TemporaryDirectory() as td:
            _root, builder_bin, prof_dir = _setup_v4_launcher_tree(Path(td))
            pfile = prof_dir / "profile.json"
            inode_before = pfile.stat().st_ino

            # Legacy mod.json folder should auto-upgrade to sibling mod.toml
            legacy_mod = prof_dir / "mods" / "Legacy_Audio"
            (legacy_mod / "romfs").mkdir(parents=True)
            (legacy_mod / "mod.json").write_text(
                json.dumps({"id": "author/legacy_audio", "name": "Legacy Audio", "version": "2.1"}),
                encoding="utf-8",
            )

            doc = longshot_v4.sync_profile_mods(
                prof_dir,
                [
                    longshot_v4.ProfileModSpec("impshot/zz_midna_compat_overlay", "mods/zz_Midna_Compat_Overlay", True, "last"),
                    longshot_v4.ProfileModSpec("author/legacy_audio", "mods/Legacy_Audio", True, "normal"),
                ],
            )
            self.assertEqual(pfile.stat().st_ino, inode_before, "profile.json inode must stay identical for Landlock!")
            self.assertFalse((prof_dir / "profile.json.bak").exists())
            self.assertTrue((legacy_mod / "mod.toml").is_file())
            self.assertEqual(doc["impshot"], {"party_id": "keep-me", "companion": True})
            self.assertEqual(doc["upscalers"], ["dlss"])
            # Source mod + normal manual mod come BEFORE `order = "last"` overlay!
            mod_ids = [m["id"] for m in doc["mods"]]
            self.assertEqual(mod_ids, ["source/hd_pack", "author/legacy_audio", "impshot/zz_midna_compat_overlay"])

            # Verify `<pid> <epoch>` old-style token blocks concurrent writers
            lock_p = prof_dir / longshot_v4.EDIT_LOCK_FILENAME
            lock_p.write_text(f"99999 {int(time.time())}", encoding="ascii")
            with self.assertRaises(TimeoutError):
                with longshot_v4.profile_edit_lock(prof_dir, timeout=0.08):
                    pass
            lock_p.unlink()

            # Launch plan MUST use `<builder> play --profile <prof_dir>`, never `longshot-game`
            game_bin = next((builder_bin.parent / "builds").rglob("longshot-game*"))
            plan = longshot_v4.build_launch_plan(game_bin, mods_dir=prof_dir / "mods")
            self.assertTrue(plan.is_v4)
            self.assertEqual(plan.binary.resolve(), builder_bin.resolve())
            self.assertEqual(len(plan.argv), 4)
            self.assertEqual(Path(plan.argv[0]).resolve(), builder_bin.resolve())
            self.assertEqual(plan.argv[1:3], ["play", "--profile"])
            self.assertEqual(Path(plan.argv[3]).resolve(), prof_dir.resolve())

    def test_bare_legacy_profile_json_has_no_recursion_and_does_not_leak_host_homes(self):
        with tempfile.TemporaryDirectory() as td:
            bare_prof = Path(td) / "legacy_profile"
            bare_prof.mkdir(parents=True)
            (bare_prof / "profile.json").write_text(
                json.dumps({"name": "AcceptTest", "color": "#7CC242", "start_slot": "slot_00"}),
                encoding="utf-8",
            )
            self.assertFalse(longshot_v4.is_longshot_v4_port(bare_prof))
            self.assertIsNone(longshot_v4.find_longshot_v4_builder(bare_prof))
            self.assertEqual(pc_port.options_ini(bare_prof), bare_prof / "settings.ini")

    def test_50_slot_save_mapping_and_party_summary(self):
        self.assertEqual(longshot_v4.describe_save_slot("slot_00")["label"], "File 1")
        self.assertFalse(longshot_v4.describe_save_slot("slot_05")["is_master_quest"])
        self.assertEqual(longshot_v4.describe_save_slot("slot_05")["file_number"], 6)

        self.assertEqual(longshot_v4.describe_save_slot("slot_06")["label"], "MQ File 1")
        self.assertTrue(longshot_v4.describe_save_slot("slot_11")["is_master_quest"])
        self.assertEqual(longshot_v4.describe_save_slot("slot_11")["file_number"], 6)

        self.assertEqual(longshot_v4.describe_save_slot("slot_12")["label"], "File 7")
        self.assertEqual(longshot_v4.describe_save_slot("slot_13")["label"], "MQ File 7")
        self.assertEqual(longshot_v4.describe_save_slot("slot_98")["label"], "File 50")
        self.assertEqual(longshot_v4.describe_save_slot("slot_99")["label"], "MQ File 50")

        summary = party_save_data.build_party_summary_from_counts(
            {},
            set(),
            set(),
            done=5,
            total=100,
            slot="slot_13",
            started=True,
        )
        self.assertEqual(summary["slot_label"], "MQ File 7")
        self.assertEqual(summary["file_number"], 7)
        self.assertEqual(summary["quest"], "mq")
        self.assertTrue(summary["is_master_quest"])


# ---------------------------------------------------------------------------
# 3. `settings/settings.toml` & TurboA `[lines]` Remap + Heal
# ---------------------------------------------------------------------------

class SettingsTomlTurboATests(unittest.TestCase):
    def test_turbo_a_remaps_and_heals_settings_toml_preserving_other_tables(self):
        with tempfile.TemporaryDirectory() as td:
            _root, _builder, prof_dir = _setup_v4_launcher_tree(Path(td))
            stoml = prof_dir / "settings" / "settings.toml"
            initial_toml = (
                '["system/graphics"]\n'
                "frame_rate = 120\n\n"
                '["system/interface"]\n'
                'game_language = "USen"\n\n'
                "[lines]\n"
                'pad_a = "0"\n'
                'key_a = "69,0"\n'
            )
            stoml.write_text(initial_toml, encoding="utf-8")

            self.assertEqual(pc_port.options_ini(prof_dir), stoml)
            state_json = Path(td) / "turbo_binds.json"
            ta = turbo_a.TurboA(prof_dir, state_path=state_json, log_path=Path(td) / "turbo.log")

            player_binds = ta.remap()
            self.assertIsNotNone(player_binds)
            self.assertEqual(player_binds["pad_a"], 0)
            self.assertEqual(player_binds["key_a"], (69, 0))

            remapped_txt = stoml.read_text(encoding="utf-8")
            parsed_remap = tomllib.loads(remapped_txt)
            self.assertEqual(parsed_remap["system/graphics"]["frame_rate"], 120)
            self.assertEqual(parsed_remap["system/interface"]["game_language"], "USen")
            self.assertEqual(parsed_remap["lines"]["pad_a"], "-1")
            self.assertEqual(parsed_remap["lines"]["key_a"], f"{turbo_a.VIRTUAL_A},0")
            self.assertTrue(turbo_a.is_any_remapped(remapped_txt))

            ta.restore()
            healed_txt = stoml.read_text(encoding="utf-8")
            parsed_healed = tomllib.loads(healed_txt)
            self.assertEqual(parsed_healed["system/graphics"]["frame_rate"], 120)
            self.assertEqual(parsed_healed["lines"]["pad_a"], "0")
            self.assertEqual(parsed_healed["lines"]["key_a"], "69,0")
            self.assertFalse(turbo_a.is_any_remapped(healed_txt))


# ---------------------------------------------------------------------------
# 4. Parties `saves/modstore/save/<uid>` Archiving & `.longshot-save-transfer.lock`
# ---------------------------------------------------------------------------

class PartiesModstoreAndLockTests(unittest.TestCase):
    def test_party_switch_archives_and_restores_modstore_and_honors_save_lock(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            _root, _builder, prof_dir = _setup_v4_launcher_tree(base / "ls4")
            mods_dir = prof_dir / "mods"
            uid = longshot_v4.DEFAULT_ACCOUNT_UID
            saves_acc = prof_dir / "saves" / "save" / uid
            modstore_acc = prof_dir / "saves" / "modstore" / "save" / uid

            seed_a = _make_valid_seed(base / "seeds", "PartySeedA")
            seed_b = _make_valid_seed(base / "seeds", "PartySeedB")

            with mock.patch.object(parties, "running_game", return_value=None):
                lib = parties.PartyLibrary(base / "Parties")
                pa = lib.create("Adventure A", seed_a, mods_dir, saves_acc)
                pb = lib.create("Adventure B", seed_b, mods_dir, saves_acc)

                lib.activate(pa["id"])
                (saves_acc / "slot_12").mkdir(parents=True, exist_ok=True)
                (saves_acc / "slot_12" / "progress.sav").write_bytes(b"SAVE-A-SLOT-12")
                (modstore_acc / "slot_12").mkdir(parents=True, exist_ok=True)
                (modstore_acc / "slot_12" / "impshot~companion.json").write_text('{"chest_notes": 7}', encoding="utf-8")

                # Switch to B -> A's modstore must be archived and removed from live saves/modstore!
                lib.activate(pb["id"])
                self.assertFalse((modstore_acc / "slot_12" / "impshot~companion.json").exists())
                (saves_acc / "slot_13").mkdir(parents=True, exist_ok=True)
                (saves_acc / "slot_13" / "progress.sav").write_bytes(b"SAVE-B-MQ-7")
                (modstore_acc / "slot_13").mkdir(parents=True, exist_ok=True)
                (modstore_acc / "slot_13" / "impshot~companion.json").write_text('{"mq": true}', encoding="utf-8")

                # Switch back to A -> A's slot_12 progress.sav AND modstore JSON must be restored!
                lib.activate(pa["id"])
                self.assertEqual((saves_acc / "slot_12" / "progress.sav").read_bytes(), b"SAVE-A-SLOT-12")
                self.assertEqual(
                    json.loads((modstore_acc / "slot_12" / "impshot~companion.json").read_text(encoding="utf-8")),
                    {"chest_notes": 7},
                )
                self.assertFalse((modstore_acc / "slot_13").exists())

                pdoc = longshot_v4.read_profile_json(prof_dir)
                enabled_paths = [m.get("path") for m in pdoc["mods"] if m.get("on") is not False and m.get("path")]
                self.assertIn(f"mods/{pa['mod_name']}", enabled_paths)
                self.assertNotIn(f"mods/{pb['mod_name']}", enabled_paths)


# ---------------------------------------------------------------------------
# 5. Midna `zz_Midna_Compat_Overlay` Thin Overlay, Full Pack Toggle & v4 Preflight
# ---------------------------------------------------------------------------

class MidnaThinOverlayAndPreflightV4Tests(unittest.TestCase):
    def _build_vanilla_romfs(self, root: Path) -> tuple[Path, midna_formats.CodecBundle]:
        romfs = root / "vanilla_romfs"
        (romfs / "Pack").mkdir(parents=True, exist_ok=True)
        (romfs / "Pack" / "ZsDic.pack.zs").write_bytes(_build_synthetic_zsdic_pack())
        codecs = midna_formats.CodecBundle(str(romfs))

        # Base RESTBL 1.1.1
        t_van = restbl.ResourceSizeTable.from_binary(
            self._empty_restbl_bytes()
        )
        t_van.set_size("Model/Weapon_Sword_001.bfres", 4096)
        t_van.set_size("Sound/Resource/Bgm.bars", 4096)
        rstb_p = romfs / "System" / "Resource" / "ResourceSizeTable.Product.111.Nin_Ounce_NVN2.rsizetable.zs"
        rstb_p.parent.mkdir(parents=True, exist_ok=True)
        midna_formats.write_maybe_zstd(str(rstb_p), t_van.to_binary(), codecs.cctx_raw, codecs)

        # Base USen.Product.110.sarc.zs
        base_pouch = _make_msbt(
            {
                "Obj_Rupee_Green_Name": b"Green Rupee\x00",
                "Obj_Rupee_Green_GetCaption": b"Worth one rupee.\x00",
            }
        )
        base_talk = _make_msbt({"Talk_01": b"Hello, young man!\x00"})
        base_mal_raw = byml_codec.build_sarc(
            {"ActorMsg/PouchContent.msbt": base_pouch, "EventFlowMsg/Npc.msbt": base_talk},
            alignment=8,
        )
        (romfs / "Mals").mkdir(parents=True, exist_ok=True)
        midna_formats.write_maybe_zstd(
            str(romfs / "Mals" / "USen.Product.110.sarc.zs"),
            base_mal_raw,
            codecs.cctx_raw,
            codecs,
        )
        midna_formats.write_maybe_zstd(
            str(romfs / "Mals" / "USen.Product.100.sarc.zs"),
            base_mal_raw,
            codecs.cctx_raw,
            codecs,
        )

        # Base Player_Child.pack.zs
        base_actor_bgyml = bytes(
            byml.Writer(
                {
                    "Components": {
                        "ModelInfoRef": "Work/Component/ModelInfo/Player_Child.bgyml",
                        "ConditionParamRef": "Work/Component/ConditionParam/Player_Child.bgyml",
                    }
                },
                be=False,
                version=7,
            ).get_bytes()
        )
        (romfs / "Pack" / "Actor").mkdir(parents=True, exist_ok=True)
        midna_formats.write_maybe_zstd(
            str(romfs / "Pack" / "Actor" / "Player_Child.pack.zs"),
            byml_codec.build_sarc({"Actor/Player_Child.engine__actor__ActorParam.bgyml": base_actor_bgyml}, alignment=8),
            codecs.cctx_pack,
            codecs,
        )

        # Base BARS
        base_bars = _make_bars_blob([(0x11111111, "HyruleField", b"VAN_A"), (0x22222222, "Market", b"VAN_B")])
        (romfs / "Sound" / "Resource").mkdir(parents=True, exist_ok=True)
        (romfs / "Sound" / "Resource" / "Bgm.bars").write_bytes(base_bars)

        return romfs, codecs

    @staticmethod
    def _empty_restbl_bytes() -> bytes:
        # Minimal valid RESTBL v1 binary header (magic 'RESTBL', version=1, string_block_size=32, crc_cnt=0, name_cnt=0)
        return struct.pack("<6sIIII", b"RESTBL", 1, 32, 0, 0)

    def test_thin_overlay_preserves_seed_sha256_merges_subfiles_and_toggles_full_pack(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            _root, _builder, prof_dir = _setup_v4_launcher_tree(base / "ls4")
            romfs, codecs = self._build_vanilla_romfs(base)

            with mock.patch.object(midna_config, "read_randomizer_state", return_value={}):
                cfg = midna_config.AppConfig(settings_path=str(base / "midna_settings.json"))
            cfg.romfs_dir = str(romfs)
            cfg.live_mods_dir = str(prof_dir / "mods")
            cfg.workspace_dir = str(base / "midna_ws")
            cfg.sandbox_mode = False
            self.assertTrue(cfg.is_longshot_v4_target())
            self.assertTrue(cfg.effective_thin_overlay_mode())

            # 1. Playable Nabooru character mod with .100 Mals + Player_Child.pack.zs + swapped Npc_Nabooru.pack.zs with cloth
            char_dir = base / "mods_pool" / "Playable_Nabooru"
            (char_dir / "romfs" / "Pack" / "Actor").mkdir(parents=True)
            (char_dir / "romfs" / "Mals").mkdir(parents=True)
            char_actor = bytes(
                byml.Writer(
                    {
                        "Components": {
                            "ModelInfoRef": "Work/Component/ModelInfo/Player_Nabooru_Child.bgyml",
                            "ConditionParamRef": "Work/Component/ConditionParam/Player_Child.bgyml",
                        }
                    },
                    be=False,
                    version=7,
                ).get_bytes()
            )
            midna_formats.write_maybe_zstd(
                str(char_dir / "romfs" / "Pack" / "Actor" / "Player_Child.pack.zs"),
                byml_codec.build_sarc({"Actor/Player_Child.engine__actor__ActorParam.bgyml": char_actor}, alignment=8),
                codecs.cctx_pack,
                codecs,
            )
            npc_csp = bytes(
                byml.Writer({"ClothList": ["GerudoCape"]}, be=False, version=7).get_bytes()
            )
            midna_formats.write_maybe_zstd(
                str(char_dir / "romfs" / "Pack" / "Actor" / "Npc_Nabooru.pack.zs"),
                byml_codec.build_sarc(
                    {
                        "Phive/ControllerSetParam/Npc_Nabooru.bgyml": npc_csp,
                        "Phive/ClothParam/Npc_Nabooru.bgyml": npc_csp,
                    },
                    alignment=8,
                ),
                codecs.cctx_pack,
                codecs,
            )
            char_talk = _make_msbt({"Talk_01": b"Hello, young Gerudo!\x00"})
            char_pouch = _make_msbt(
                {
                    "Obj_Rupee_Green_Name": b"Green Rupee\x00",
                    "Obj_Rupee_Green_GetCaption": b"Worth one rupee.\x00",
                }
            )
            midna_formats.write_maybe_zstd(
                str(char_dir / "romfs" / "Mals" / "USen.Product.100.sarc.zs"),
                byml_codec.build_sarc(
                    {"ActorMsg/PouchContent.msbt": char_pouch, "EventFlowMsg/Npc.msbt": char_talk},
                    alignment=8,
                ),
                codecs.cctx_raw,
                codecs,
            )

            # 2. Randomizer seed installed directly in `<profile>/mods/OoT_Randomizer_<id>`
            rando_actor = bytes(
                byml.Writer(
                    {
                        "Components": {
                            "ModelInfoRef": "Work/Component/ModelInfo/Player_Child.bgyml",
                            "ConditionParamRef": "Work/Component/ConditionParam/Player_Child_IceTrap.bgyml",
                        }
                    },
                    be=False,
                    version=7,
                ).get_bytes()
            )
            rando_pouch = _make_msbt(
                {
                    "Obj_Rupee_Green_Name": b"Green Rupee\x00",
                    "Obj_Rupee_Green_GetCaption": b"Worth one rupee.\x00",
                    "Item_Forge_Blade_Name": b"Master Sword Blade\x00",
                    "Item_Forge_Blade_Caption": b"One of three forged pieces.\x00",
                }
            )
            rando_talk = _make_msbt({"Talk_01": b"Hello, young man!\x00"})
            seed_dir = _make_valid_seed(
                prof_dir / "mods",
                "ThinOverlaySeed",
                extra_romfs_files={
                    "Pack/Actor/Player_Child.pack.zs": codecs.cctx_pack.compress(
                        byml_codec.build_sarc({"Actor/Player_Child.engine__actor__ActorParam.bgyml": rando_actor}, alignment=8)
                    ),
                    "Mals/USen.Product.110.sarc.zs": codecs.cctx_raw.compress(
                        byml_codec.build_sarc(
                            {"ActorMsg/PouchContent.msbt": rando_pouch, "EventFlowMsg/Npc.msbt": rando_talk},
                            alignment=8,
                        )
                    ),
                },
            )

            # 3. Two user mods in staged_mods: oversized .bfres + disjoint .bars tracks + one unchecked mod in live mods/
            mod_sword = Path(cfg.staged_mods_dir) / "HD_Big_Sword"
            (mod_sword / "romfs" / "Model").mkdir(parents=True, exist_ok=True)
            (mod_sword / "romfs" / "Sound" / "Resource").mkdir(parents=True, exist_ok=True)
            big_bfres = b"FRES_BIG_" + (b"\xAA" * 16384)
            (mod_sword / "romfs" / "Model" / "Weapon_Sword_001.bfres.zs").write_bytes(zstd.ZstdCompressor().compress(big_bfres))
            (mod_sword / "romfs" / "Sound" / "Resource" / "Bgm.bars").write_bytes(
                _make_bars_blob([(0x11111111, "HyruleField", b"CUSTOM_FIELD"), (0x22222222, "Market", b"VAN_B")])
            )

            mod_music = Path(cfg.staged_mods_dir) / "Custom_Market_BGM"
            (mod_music / "romfs" / "Sound" / "Resource").mkdir(parents=True, exist_ok=True)
            (mod_music / "romfs" / "Sound" / "Resource" / "Bgm.bars").write_bytes(
                _make_bars_blob([(0x11111111, "HyruleField", b"VAN_A"), (0x22222222, "Market", b"CUSTOM_MARKET")])
            )

            unchecked_live = prof_dir / "mods" / "Unchecked_Texture_Mod"
            (unchecked_live / "romfs" / "Model").mkdir(parents=True, exist_ok=True)
            (unchecked_live / "romfs" / "Model" / "Shield.bfres").write_bytes(b"SHIELD")

            logs: list[str] = []
            midna_merger.run_build(
                cfg,
                midna_merger.BuildOptions(
                    char_path=str(char_dir),
                    rando_path=str(seed_dir),
                    enabled_standalone_names=["HD_Big_Sword", "Custom_Market_BGM"],
                    prefer_rando_logo=True,
                    auto_merge_bars=True,
                ),
                log=logs.append,
            )

            overlay_dir = prof_dir / "mods" / longshot_v4.MIDNA_COMPAT_OVERLAY_FOLDER
            self.assertTrue(overlay_dir.is_dir())
            self.assertFalse((prof_dir / "mods" / "Merged_Zelda_Rando").exists())

            # Seed folder was NOT moved to ArchivedSeeds and `read_artifact` SHA-256 verification STILL PASSES!
            self.assertTrue(seed_dir.is_dir())
            verified_manifest, _ = read_artifact(seed_dir)
            self.assertEqual(verified_manifest["seed_id"], json.loads((seed_dir / "manifest.json").read_text())["seed_id"])

            # Unchecked live mod was NOT moved to disabled_mods/ — it stays in mods/ with `on: false`!
            self.assertTrue(unchecked_live.is_dir())
            self.assertFalse(Path(cfg.disabled_mods_dir, "Unchecked_Texture_Mod").exists())

            # Original .bars files were NOT removed or stashed into bars_originals/!
            self.assertTrue((mod_sword / "romfs" / "Sound" / "Resource" / "Bgm.bars").is_file())
            self.assertTrue((mod_music / "romfs" / "Sound" / "Resource" / "Bgm.bars").is_file())
            self.assertFalse(os.path.isdir(cfg.bars_originals_dir) and any(os.scandir(cfg.bars_originals_dir)))

            # Verify Thin Overlay did NOT copy single-owner `Weapon_Sword_001.bfres.zs`, yet bumped RESTBL by +20 MiB!
            self.assertFalse((overlay_dir / "romfs" / "Model" / "Weapon_Sword_001.bfres.zs").exists())
            ov_rstb_raw, _ = midna_formats.read_maybe_zstd(str(overlay_dir / midna_config.RSTB_REL), codecs)
            t_ov = restbl.ResourceSizeTable.from_binary(ov_rstb_raw)
            self.assertGreaterEqual(t_ov.get_size("Model/Weapon_Sword_001.bfres"), len(big_bfres) + 20 * 1024 * 1024)

            # Verify 3-way merged BARS inside Thin Overlay contains BOTH custom tracks!
            ov_bars = midna_formats.parse_bars((overlay_dir / "romfs" / "Sound" / "Resource" / "Bgm.bars").read_bytes())
            self.assertTrue(ov_bars.entries[0x11111111].asset.startswith(b"CUSTOM_FIELD"))
            self.assertTrue(ov_bars.entries[0x22222222].asset.startswith(b"CUSTOM_MARKET"))

            # Verify 3-way merged Mals (.100 Nabooru + .110 Rando + synthesized shop captions)!
            ov_mal_raw, _ = midna_formats.read_maybe_zstd(
                str(overlay_dir / "romfs" / "Mals" / "USen.Product.110.sarc.zs"), codecs
            )
            ov_mal_sarc = oead.Sarc(ov_mal_raw)
            talk_merged = msbt.load(bytes(ov_mal_sarc.get_file("EventFlowMsg/Npc.msbt").data))
            pouch_merged = msbt.load(bytes(ov_mal_sarc.get_file("ActorMsg/PouchContent.msbt").data))
            self.assertEqual(talk_merged.get("Talk_01"), b"Hello, young Gerudo!\x00")
            self.assertEqual(pouch_merged.get("Item_Forge_Blade_ShopCaption"), b"One of three forged pieces.\x00")
            self.assertEqual(pouch_merged.get("TBox_Rupee_Green_ShopCaption"), b"Worth one rupee.\x00")

            # Verify 3-way merged Player_Child.pack.zs + Havok cloth-stripped Npc_Nabooru.pack.zs!
            ov_pc_raw, _ = midna_formats.read_maybe_zstd(
                str(overlay_dir / "romfs" / "Pack" / "Actor" / "Player_Child.pack.zs"), codecs
            )
            pc_doc = byml.Byml(
                bytes(oead.Sarc(ov_pc_raw).get_file("Actor/Player_Child.engine__actor__ActorParam.bgyml").data)
            ).parse()
            self.assertEqual(pc_doc["Components"]["ModelInfoRef"], "Work/Component/ModelInfo/Player_Nabooru_Child.bgyml")
            self.assertEqual(pc_doc["Components"]["ConditionParamRef"], "Work/Component/ConditionParam/Player_Child_IceTrap.bgyml")

            ov_npc_raw, _ = midna_formats.read_maybe_zstd(
                str(overlay_dir / "romfs" / "Pack" / "Actor" / "Npc_Nabooru.pack.zs"), codecs
            )
            ov_npc_sarc = oead.Sarc(ov_npc_raw)
            self.assertIsNone(ov_npc_sarc.get_file("Phive/ClothParam/Npc_Nabooru.bgyml"))
            csp_after = byml.Byml(bytes(ov_npc_sarc.get_file("Phive/ControllerSetParam/Npc_Nabooru.bgyml").data)).parse()
            self.assertEqual(csp_after["ClothList"], [])

            # Verify profile.json["mods"] load order & disabled flags
            pdoc = longshot_v4.read_profile_json(prof_dir)
            mods_by_path = {m.get("path"): m for m in pdoc["mods"] if m.get("path")}
            self.assertFalse(mods_by_path["mods/Unchecked_Texture_Mod"]["on"])
            self.assertTrue(mods_by_path[f"mods/{seed_dir.name}"]["on"])
            self.assertEqual(pdoc["mods"][-1]["id"], longshot_v4.MIDNA_COMPAT_OVERLAY_ID)
            self.assertTrue(pdoc["mods"][-1]["on"])
            self.assertEqual(qt_state.find_installed_seed_dir(str(prof_dir / "mods")).resolve(), seed_dir.resolve())

            # Verify Party Health reports green with NO `dual_seed_enabled` warning!
            with mock.patch.object(parties, "running_game", return_value=None):
                plib = parties.PartyLibrary(base / "PartiesHealth")
                saves_acc = prof_dir / "saves" / "save" / longshot_v4.DEFAULT_ACCOUNT_UID
                adopted = plib.create("ThinHealth", seed_dir, prof_dir / "mods", saves_acc, capture=True)
                health = party_health.check_party_health(plib, adopted["id"])
                self.assertTrue(health["ok"])
                codes = {c["code"] for c in health["checks"]}
                self.assertIn("live_merged", codes)
                self.assertIn("live_seed", codes)
                self.assertNotIn("dual_seed_enabled", codes)

            # Verify Zero-Copy Sandbox Mode on Longshot 4.0.0 materializes `profiles/midna-sandbox`!
            cfg.sandbox_mode = True
            midna_merger.run_build(
                cfg,
                midna_merger.BuildOptions(
                    char_path=str(char_dir),
                    rando_path=str(seed_dir),
                    enabled_standalone_names=["HD_Big_Sword", "Custom_Market_BGM"],
                ),
                log=logs.append,
            )
            sandbox_prof = Path(cfg.sandbox_v4_profile_dir)
            self.assertTrue((sandbox_prof / "profile.json").is_file())
            self.assertTrue((sandbox_prof / "mods" / longshot_v4.MIDNA_COMPAT_OVERLAY_FOLDER / "mod.toml").is_file())
            self.assertTrue((sandbox_prof / "mods" / "HD_Big_Sword").is_symlink() or (sandbox_prof / "mods" / "HD_Big_Sword").is_dir())
            cfg.sandbox_mode = False

            # Toggle Full Standalone Pack ON -> builds Merged_Zelda_Rando & cleans up zz_Midna_Compat_Overlay!
            cfg.full_standalone_pack = True
            midna_merger.run_build(
                cfg,
                midna_merger.BuildOptions(
                    char_path=str(char_dir),
                    rando_path=str(seed_dir),
                    enabled_standalone_names=["HD_Big_Sword", "Custom_Market_BGM"],
                    full_standalone_pack=True,
                ),
                log=logs.append,
            )
            self.assertTrue((prof_dir / "mods" / "Merged_Zelda_Rando" / "mod.toml").is_file())
            self.assertFalse(overlay_dir.exists())

    def test_v4_preflight_allows_ips_and_sites_detects_overlap_and_blocks_exlaunch(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            _root, _builder, prof_dir = _setup_v4_launcher_tree(base / "ls4")
            romfs, _codecs = self._build_vanilla_romfs(base)

            with mock.patch.object(midna_config, "read_randomizer_state", return_value={}):
                cfg = midna_config.AppConfig(settings_path=str(base / "pf_settings.json"))
            cfg.romfs_dir = str(romfs)
            cfg.live_mods_dir = str(prof_dir / "mods")
            cfg.workspace_dir = str(base / "pf_ws")
            cfg.sandbox_mode = False

            # Build valid IPS archive patching offset 0x001000..0x001004 + sites.toml
            ips_blob = b"PATCH" + (0x001000).to_bytes(3, "big") + (4).to_bytes(2, "big") + b"\x11\x22\x33\x44" + b"EOF"
            good_zip = base / "code_mod_v4.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("MyCodeMod/mod.toml", 'id = "author/code_mod"\nname = "Code Mod"\nversion = "1.0.0"\npermissions = ["exefs"]\n')
                zf.writestr("MyCodeMod/sites.toml", '[[patch]]\nsite = "test"\n')
                zf.writestr("MyCodeMod/exefs/100.ips", ips_blob)

            with midna_preflight.ArchiveHandle(str(good_zip)) as arc:
                variants, exefs_hits = midna_preflight.list_archive_variants(arc)
                self.assertEqual(variants, ["MyCodeMod"])
                self.assertEqual(len(exefs_hits), 1)
                rep_v4 = midna_preflight.inspect_archive(arc, cfg, "MyCodeMod", [])
                self.assertEqual(rep_v4.verdict, "NEEDS_ATTENTION")
                statuses = {r.status for r in rep_v4.rows}
                self.assertIn("EXEFS_V4_OK", statuses)
                self.assertIn("SITES_V4_OK", statuses)

                extracted = Path(midna_preflight.install_archive_to_dir(arc, "MyCodeMod", "MyCodeMod", cfg.staged_mods_dir))
                self.assertTrue((extracted / "exefs" / "100.ips").is_file())
                self.assertTrue((extracted / "sites.toml").is_file())

                # Overlapping enabled mod patching 0x001002..0x001006 -> EXEFS_OVERLAP!
                overlap_mod_dir = base / "ExistingIpsMod"
                (overlap_mod_dir / "exefs").mkdir(parents=True)
                overlap_ips = b"PATCH" + (0x001002).to_bytes(3, "big") + (4).to_bytes(2, "big") + b"\xAA\xBB\xCC\xDD" + b"EOF"
                (overlap_mod_dir / "exefs" / "100.ips").write_bytes(overlap_ips)
                enabled_existing = [
                    midna_config.StandaloneMod("ExistingIpsMod", str(overlap_mod_dir), "live", 0, [])
                ]
                rep_overlap = midna_preflight.inspect_archive(arc, cfg, "MyCodeMod", enabled_existing)
                self.assertIn("EXEFS_OVERLAP", {r.status for r in rep_overlap.rows})

                # On legacy Longshot 3.x (non-v4), the same IPS mod is UNSUPPORTED!
                cfg.live_mods_dir = str(base / "legacy_port" / "mods")
                rep_legacy = midna_preflight.inspect_archive(arc, cfg, "MyCodeMod", [])
                self.assertEqual(rep_legacy.verdict, "UNSUPPORTED")

            # Atmosphere exlaunch (subsdk9 + main.npdm) MUST still be UNSUPPORTED on Longshot 4.0.0!
            cfg.live_mods_dir = str(prof_dir / "mods")
            exlaunch_zip = base / "exlaunch_mod.zip"
            with zipfile.ZipFile(exlaunch_zip, "w") as zf:
                zf.writestr("ExlaunchMod/exefs/subsdk9", b"\x7fELF...exlaunch...")
                zf.writestr("ExlaunchMod/exefs/main.npdm", b"META...")
            with midna_preflight.ArchiveHandle(str(exlaunch_zip)) as arc_ex:
                rep_ex = midna_preflight.inspect_archive(arc_ex, cfg, "ExlaunchMod", [])
                self.assertEqual(rep_ex.verdict, "UNSUPPORTED")


# ---------------------------------------------------------------------------
# 6. `HosControlClient` (`hos_control.py`) & `LiveGameData` / `LiveEventState`
# ---------------------------------------------------------------------------

class _MockHosControlServer:
    """Real AF_UNIX NDJSON server faithfully emulating Longshot 4.0.0 `host/control.c`."""

    def __init__(self, sock_path: Path) -> None:
        self.sock_path = sock_path
        self.mem: dict[int, int] = {}
        self.options: dict[str, int] = {"impshot_bridge_seq": 0}
        self.game_state = {
            "map": "KokiriForest_Child",
            "pos": [12.5, 0.0, -44.0],
            "age": "child",
            "event": True,
            "loading": False,
            "life": 12,
            "max_life": 12,
            "rupees": 42,
            "music": "Bgm_Kokiri",
        }
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        if sock_path.exists():
            sock_path.unlink()
        self._srv.bind(str(sock_path))
        self._srv.listen(4)
        self._srv.settimeout(0.1)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def write_bytes(self, guest_addr: int, payload: bytes) -> None:
        for i, b in enumerate(payload):
            self.mem[guest_addr + i] = b

    def read_bytes(self, guest_addr: int, size: int) -> bytes:
        return bytes(self.mem.get(guest_addr + i, 0) for i in range(size))

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.5)
        self._srv.close()
        if self.sock_path.exists():
            self.sock_path.unlink()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(0.2)
        buf = bytearray()
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                while b"\n" in buf:
                    nl = buf.index(b"\n")
                    raw = bytes(buf[:nl])
                    del buf[: nl + 1]
                    if not raw.strip():
                        continue
                    req = json.loads(raw.decode("utf-8"))
                    self._dispatch(conn, req)
        finally:
            conn.close()

    def _send_json(self, conn: socket.socket, obj: dict) -> None:
        conn.sendall((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))

    def _dispatch(self, conn: socket.socket, req: dict) -> None:
        req_id = req["id"]
        cmd = req["cmd"]

        # Stream an unsolicited async event BEFORE the reply to exercise multiplexing!
        if cmd == "subscribe":
            self._send_json(conn, {"event": "game", "frame": 100, "game": dict(self.game_state)})
            self._send_json(
                conn,
                {
                    "event": "log",
                    "frame": 101,
                    "line": '[script] [IMPSHOT_EVENT] {"kind":"chest_opened","flag":42}',
                },
            )
            self._send_json(conn, {"id": req_id, "ok": True, "frame": 101})
            return

        if cmd == "status":
            self._send_json(conn, {"id": req_id, "ok": True, "frame": 102, "pid": os.getpid(), "game": dict(self.game_state)})
            return

        if cmd == "option_set":
            val = req.get("value")
            if isinstance(val, str):
                self._send_json(conn, {"id": req_id, "ok": False, "frame": 103, "error": "bad_request", "message": "string not allowed"})
                return
            name = req["name"]
            was = self.options.get(name, 0)
            self.options[name] = int(val)
            self._send_json(conn, {"id": req_id, "ok": True, "frame": 103, "was": was, "option": {"name": name, "value": int(val)}})
            return

        if cmd == "mem_read":
            addr = int(str(req["addr"]), 0)
            # Enforce guest VA (host/control.c rejects HOST_BASE-shifted addresses as out_of_range!)
            if addr >= live_memory.HOST_BASE:
                self._send_json(conn, {"id": req_id, "ok": False, "frame": 104, "error": "out_of_range", "message": "host addr rejected"})
                return
            size = int(req["size"])
            fmt = req.get("format", "hex")
            raw = self.read_bytes(addr, size)
            enc = base64.b64encode(raw).decode("ascii") if fmt == "base64" else raw.hex()
            self._send_json(conn, {"id": req_id, "ok": True, "frame": 104, "format": fmt, "addr": addr, "size": size, "data": enc})
            return

        if cmd == "mem_read_many":
            rlist = req["ranges"]
            fmt = req.get("format", "hex")
            # Faithfully reproduce `host/control.c:1941` 1-range flat reply quirk!
            if len(rlist) == 1:
                addr = int(str(rlist[0]["addr"]), 0)
                size = int(rlist[0]["size"])
                raw = self.read_bytes(addr, size)
                enc = base64.b64encode(raw).decode("ascii") if fmt == "base64" else raw.hex()
                self._send_json(conn, {"id": req_id, "ok": True, "frame": 105, "format": fmt, "addr": addr, "size": size, "data": enc})
                return
            out_ranges = []
            for item in rlist:
                addr = int(str(item["addr"]), 0)
                size = int(item["size"])
                raw = self.read_bytes(addr, size)
                enc = base64.b64encode(raw).decode("ascii") if fmt == "base64" else raw.hex()
                out_ranges.append({"addr": addr, "size": size, "data": enc})
            self._send_json(conn, {"id": req_id, "ok": True, "frame": 105, "format": fmt, "ranges": out_ranges})
            return

        if cmd == "mem_write":
            addr = int(str(req["addr"]), 0)
            if addr >= live_memory.HOST_BASE:
                self._send_json(conn, {"id": req_id, "ok": False, "frame": 106, "error": "out_of_range", "message": "host addr rejected"})
                return
            if "base64" in req:
                raw = base64.b64decode(req["base64"])
            else:
                raw = bytes.fromhex(req["hex"])
            self.write_bytes(addr, raw)
            self._send_json(conn, {"id": req_id, "ok": True, "frame": 106, "wrote": len(raw), "addr": addr})
            return

        self._send_json(conn, {"id": req_id, "ok": False, "frame": 109, "error": "unknown_cmd", "message": cmd})


@unittest.skipIf(os.name == "nt", "AF_UNIX mock server test runs on POSIX")
class HosControlAndLiveMemoryIntegrationTests(unittest.TestCase):
    def test_hos_control_protocol_quirks_live_gamedata_set_bool_and_fallback(self):
        priv_dir = hos_control.ensure_private_control_dir("impshot-test")
        self.assertEqual(priv_dir.stat().st_mode & 0o777, 0o700)
        sock_path = priv_dir / f"ctl-{os.getpid()}.sock"
        srv = _MockHosControlServer(sock_path)
        self.addCleanup(srv.close)

        # Build valid GameDataMgr in mock guest RAM:
        # slot (0x84C9E180) -> holder (0x10001000) -> manager (0x10002000)
        holder = 0x10001000
        manager = 0x10002000
        entries_addr = 0x10003000
        table_addr = 0x10004000
        ap_flag_hash = 0x1234ABCD
        table_size = 8
        count = 2

        srv.write_bytes(live_memory.GAMEDATA_SLOT, struct.pack("<Q", holder))
        srv.write_bytes(holder, struct.pack("<Q", manager))
        mgr_hdr = bytearray(48)
        struct.pack_into("<I", mgr_hdr, 16, count)
        struct.pack_into("<Q", mgr_hdr, 24, entries_addr)
        struct.pack_into("<Q", mgr_hdr, 32, table_addr)
        struct.pack_into("<I", mgr_hdr, 44, table_size)
        srv.write_bytes(manager, bytes(mgr_hdr))

        # Entry 0: SEQUENCE_IS_CHILDHOOD = True; Entry 1: ap_flag_hash = False
        ent0 = bytearray(24)
        ent0[22] = 1
        ent1 = bytearray(24)
        ent1[22] = 0
        srv.write_bytes(entries_addr, bytes(ent0 + ent1))

        tbl = bytearray(table_size * 8)
        s0 = live_memory.SEQUENCE_IS_CHILDHOOD % table_size
        struct.pack_into("<II", tbl, s0 * 8, live_memory.SEQUENCE_IS_CHILDHOOD, 0)
        s1 = ap_flag_hash % table_size
        if s1 == s0:
            s1 = (s1 + 1) % table_size
        struct.pack_into("<II", tbl, s1 * 8, ap_flag_hash, 1)
        srv.write_bytes(table_addr, bytes(tbl))

        # 1. Direct client checks: subscribe, async [IMPSHOT_EVENT], 1-range flat quirk, >512 KiB chunked read, HOST_BASE strip
        with hos_control.HosControlClient(sock_path) as cli:
            cli.subscribe(events=("game", "log"), every=10, changes=True)
            evs = cli.poll_events()
            self.assertGreaterEqual(len(evs), 2)
            comp_evs = cli.pop_companion_events()
            self.assertEqual(comp_evs, [{"kind": "chest_opened", "flag": 42}])

            # 1-range mem_read_many flat reply normalization!
            one = cli.mem_read_many([(live_memory.HOST_BASE + live_memory.GAMEDATA_SLOT, 8)])
            self.assertEqual(len(one), 1)
            self.assertEqual(struct.unpack("<Q", one[0])[0], holder)

            # Chunked read across MAX_SINGLE_MEM_READ (> 512 KiB)
            big_blob = cli.mem_read(0x20000000, hos_control.MAX_SINGLE_MEM_READ + 1024)
            self.assertEqual(len(big_blob), hos_control.MAX_SINGLE_MEM_READ + 1024)

            # Companion bridge_state.json + integer option_set
            with tempfile.TemporaryDirectory() as prof_td:
                bpath, seq = hos_control.write_companion_bridge_state(
                    prof_td, {"toast": "Found Master Sword!"}, client=cli
                )
                self.assertTrue(bpath.is_file())
                self.assertEqual(seq, 1)
                self.assertEqual(srv.options["impshot_bridge_seq"], 1)

        # 2. LiveGameData + set_bool_in + LiveEventState over IMPSHOT_HOS_CONTROL env var!
        class _OfflineLocalMemory:
            slot = live_memory.GAMEDATA_SLOT

            def attach(self):
                raise live_memory.LiveUnavailable("local process memory unavailable in test")

            def close(self):
                pass

        with mock.patch.dict(os.environ, {"IMPSHOT_HOS_CONTROL": str(sock_path)}):
            with mock.patch.object(live_memory, "process_memory", return_value=_OfflineLocalMemory()):
                lgd = live_memory.LiveGameData()
                self.addCleanup(lgd.close)
                snap = lgd.snapshot()
                self.assertEqual(lgd.transport, "hos_control")
                self.assertTrue(snap["bool"][live_memory.SEQUENCE_IS_CHILDHOOD])
                self.assertFalse(snap["bool"][ap_flag_hash])
                self.assertEqual(snap["hos_game"]["map"], "KokiriForest_Child")

                # Write AP mailbox reception bool over HOS_CONTROL mem_write!
                self.assertTrue(live_memory.set_bool_in(lgd, ap_flag_hash, True))
                snap2 = lgd.snapshot()
                self.assertTrue(snap2["bool"][ap_flag_hash])

                # LiveEventState reads status()["game"]["event"] without touching EVENTMGR_SLOT RAM!
                ev_reader = live_memory.LiveEventState()
                self.assertTrue(ev_reader.playing())
                srv.game_state["event"] = False
                self.assertFalse(ev_reader.playing())

        # 3. Automatic fallback when IMPSHOT_HOS_CONTROL points to an offline socket
        with mock.patch.dict(os.environ, {"IMPSHOT_HOS_CONTROL": str(priv_dir / "nonexistent.sock")}):
            fallback_called = []

            class _StubFallbackMemory:
                slot = live_memory.GAMEDATA_SLOT

                def attach(self):
                    fallback_called.append(True)
                    raise live_memory.LiveUnavailable("fallback reached")

                def close(self):
                    pass

            lgd_fb = live_memory.LiveGameData()
            lgd_fb._fallback_memory = _StubFallbackMemory()
            with self.assertRaises(live_memory.LiveUnavailable) as ctx:
                lgd_fb.snapshot()
            self.assertIn("fallback reached", str(ctx.exception))
            self.assertEqual(fallback_called, [True])

    def test_mount_mod_dir_uses_real_dirs_and_hardlinks_for_osdisk_and_impshot_seed_id(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            _root, _builder, prof_dir = _setup_v4_launcher_tree(base / "ls4_hardlink")
            src_mod = base / "ext_mods" / "ZeldaHardlinkMod"
            (src_mod / "romfs" / "Model").mkdir(parents=True)
            payload = src_mod / "romfs" / "Model" / "Zelda.bfres.zs"
            payload.write_bytes(b"FRES_HARDLINK_TEST")
            (src_mod / "mod.toml").write_text('id = "local/zelda_hl"\nname = "Zelda HL"\nversion = "1.0.0"\n', encoding="utf-8")

            dst_mod = prof_dir / "mods" / "ZeldaHardlinkMod"
            longshot_v4._link_or_mount_mod_dir(src_mod, dst_mod)
            self.assertFalse(dst_mod.is_symlink(), "OsDisk refuses symlinks in mods/")
            self.assertTrue(dst_mod.is_dir())
            dst_payload = dst_mod / "romfs" / "Model" / "Zelda.bfres.zs"
            self.assertFalse(dst_payload.is_symlink())
            self.assertEqual(dst_payload.stat().st_ino, payload.stat().st_ino)
            self.assertNotEqual((dst_mod / "mod.toml").stat().st_ino, (src_mod / "mod.toml").stat().st_ino)

    def test_live_gamedata_prefers_local_process_memory_and_hardens_hos_fallback(self):
        priv_dir = hos_control.ensure_private_control_dir("impshot-prio")
        sock_path = priv_dir / f"ctl-prio-{os.getpid()}.sock"
        srv = _MockHosControlServer(sock_path)
        self.addCleanup(srv.close)

        # Build minimal GameDataMgr in mock HOS server (title screen -> manager = 0 initially)
        holder = 0x10001000
        srv.write_bytes(live_memory.GAMEDATA_SLOT, struct.pack("<Q", holder))
        srv.write_bytes(holder, struct.pack("<Q", 0))

        # 1. Local process memory succeeds -> HOS_CONTROL is NOT used!
        class _FastLocalMemory:
            slot = live_memory.GAMEDATA_SLOT

            def __init__(self):
                self.attached = False
                self.regions = {}
                table_size = 8
                mgr = 0x20002000
                entries_at = 0x20003000
                table_at = 0x20004000
                hdr = bytearray(48)
                struct.pack_into("<I", hdr, 16, 1)
                struct.pack_into("<Q", hdr, 24, entries_at)
                struct.pack_into("<Q", hdr, 32, table_at)
                struct.pack_into("<I", hdr, 44, table_size)
                ent = bytearray(24)
                ent[22] = 1
                tbl = bytearray(table_size * 8)
                s0 = live_memory.SEQUENCE_IS_CHILDHOOD % table_size
                struct.pack_into("<II", tbl, s0 * 8, live_memory.SEQUENCE_IS_CHILDHOOD, 0)
                self.regions = {
                    live_memory.GAMEDATA_SLOT: struct.pack("<Q", holder),
                    holder: struct.pack("<Q", mgr),
                    mgr: bytes(hdr),
                    entries_at: bytes(ent),
                    table_at: bytes(tbl),
                }

            def attach(self):
                self.attached = True

            def read(self, guest, size):
                for start, data in self.regions.items():
                    if start <= guest and guest + size <= start + len(data):
                        return data[guest - start : guest - start + size]
                raise live_memory.LiveUnavailable(hex(guest))

            def close(self):
                pass

        with mock.patch.dict(os.environ, {"IMPSHOT_HOS_CONTROL": str(sock_path)}):
            lgd = live_memory.LiveGameData()
            self.addCleanup(lgd.close)
            lgd._fallback_memory = _FastLocalMemory()
            snap = lgd.snapshot()
            self.assertEqual(lgd.transport, "process_memory")
            self.assertTrue(snap["bool"][live_memory.SEQUENCE_IS_CHILDHOOD])
            self.assertFalse(lgd._hos_memory.client.is_connected, "HOS_CONTROL must stay untouched when local memory works")

            # 2. When local fails and game is on title screen (manager == 0), HOS_CONTROL socket stays open!
            class _UnavailableLocal:
                slot = live_memory.GAMEDATA_SLOT

                def attach(self):
                    raise live_memory.LiveUnavailable("game not running")

                def close(self):
                    pass

            lgd._fallback_memory = _UnavailableLocal()
            with self.assertRaises(live_memory.LiveUnavailable) as ctx:
                lgd.snapshot()
            self.assertIn("not loaded yet", str(ctx.exception))
            self.assertTrue(lgd._hos_memory.client.is_connected, "Title-screen 'not loaded yet' must not close HOS_CONTROL socket")

            # Second attach() while already connected must skip status()!
            with mock.patch.object(lgd._hos_memory.client, "status", side_effect=AssertionError("status() should be skipped when connected")):
                lgd._hos_memory.attach()

    def test_hos_control_backslash_normalization_and_bridge_state_merge_pad(self):
        # Backslash normalization on path fields (preserving named pipes & non-path fields)
        sample = {
            "ok": True,
            "save_root": r"saves\save-work\5a3c\slot_00\progress.sav",
            "game": {"profile_dir": r"C:\Users\Link\profiles\default", "map": "KokiriForest_Child"},
            "pipe_path": r"\\.\pipe\longshot_ctl",
        }
        norm = hos_control._normalize_reply_paths(sample)
        self.assertEqual(norm["save_root"], "saves/save-work/5a3c/slot_00/progress.sav")
        self.assertEqual(norm["game"]["profile_dir"], "C:/Users/Link/profiles/default")
        self.assertEqual(norm["game"]["map"], "KokiriForest_Child")
        self.assertEqual(norm["pipe_path"], r"\\.\pipe\longshot_ctl")

        # write_companion_bridge_state merges existing keys & alternates trailing space pad so file size changes!
        with tempfile.TemporaryDirectory() as td:
            p1, seq1 = hos_control.write_companion_bridge_state(td, {"toasts_enabled": True, "toast_placement": 0})
            raw1 = p1.read_bytes()
            self.assertEqual(seq1, 1)
            self.assertTrue(raw1.endswith(b" \n"))

            p2, seq2 = hos_control.write_companion_bridge_state(td, {"toast_placement": 2})
            raw2 = p2.read_bytes()
            self.assertEqual(seq2, 2)
            self.assertTrue(raw2.endswith(b"}\n"))
            self.assertNotEqual(len(raw1), len(raw2), "Alternating pad must change byte size even for 0 -> 2")
            merged = json.loads(raw2.decode("utf-8"))
            self.assertEqual(merged["toasts_enabled"], True)
            self.assertEqual(merged["toast_placement"], 2)
            self.assertEqual(merged["seq"], 2)

    def test_party_save_data_live_save_work_wins_over_older_sibling(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            uid = "5a3c000000000000"
            sav_persist_0 = root / "saves" / "save" / uid / "slot_00" / "progress.sav"
            sav_persist_1 = root / "saves" / "save" / uid / "slot_01" / "progress.sav"
            sav_work_0 = root / "saves" / "save-work" / uid / "slot_00" / "progress.sav"
            sav_work_1 = root / "saves" / "save-work" / uid / "slot_01" / "progress.sav"
            for p in (sav_persist_0, sav_persist_1, sav_work_0, sav_work_1):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"SAV")

            base_ns = 1_700_000_000_000_000_000
            # Persistent slot_00 is newer than persistent slot_01
            os.utime(sav_persist_0, ns=(base_ns + 500_000_000, base_ns + 500_000_000))
            os.utime(sav_persist_1, ns=(base_ns, base_ns))
            # Case A: Live save-work slot_01 is 400ms newer than both save-work slot_00 and persistent slot_00 (>= 250ms) -> slot_01 MUST win!
            os.utime(sav_work_0, ns=(base_ns + 500_000_000, base_ns + 500_000_000))
            os.utime(sav_work_1, ns=(base_ns + 900_000_000, base_ns + 900_000_000))
            with mock.patch.object(party_save_data, "load_snapshot", return_value={"bool": {}, "bool64": {}, "int": {}}):
                picked, _, _ = party_save_data._select_party_save(root / "saves" / "save-work")
            self.assertEqual(picked, sav_work_1)

            # Case B: Startup copy burst (< 250ms apart) -> sibling mtime (slot_00) breaks tie!
            os.utime(sav_work_0, ns=(base_ns + 850_000_000, base_ns + 850_000_000))
            os.utime(sav_work_1, ns=(base_ns + 900_000_000, base_ns + 900_000_000))
            with mock.patch.object(party_save_data, "load_snapshot", return_value={"bool": {}, "bool64": {}, "int": {}}):
                picked_tie, _, _ = party_save_data._select_party_save(root / "saves" / "save-work")
            self.assertEqual(picked_tie, sav_work_0)

    def test_tracker_session_populates_last_snapshot_on_refresh(self):
        from oot_rando.tracker import auto_tracker

        with tempfile.TemporaryDirectory() as td:
            seed_dir = _make_valid_seed(Path(td), "LASTSNAP1")
            saves_dir = Path(td) / "saves"
            slot_dir = saves_dir / "slot_00"
            slot_dir.mkdir(parents=True)
            sav = slot_dir / "progress.sav"
            sav.write_bytes(b"SAV")
            fake_snap = {
                "bool": {123456789: True},
                "bool64": {},
                "bool64_complete": True,
                "int": {},
                "enum": {},
                "strings": {},
                "vectors": {},
                "sha256": "abc123",
                "mtime_ns": sav.stat().st_mtime_ns,
            }
            session = auto_tracker.TrackerSession(
                str(seed_dir), "slot_00", save_path=str(sav), manual_directory=Path(td) / "manual"
            )
            self.assertIsNone(session._last_snapshot)
            with mock.patch.object(auto_tracker, "load_snapshot", return_value=dict(fake_snap)):
                with mock.patch.object(session, "_merge_live", return_value=None):
                    session.refresh()
            self.assertIsNotNone(session._last_snapshot)
            self.assertEqual(session._last_snapshot["bool"].get(123456789), True)
            self.assertEqual(session._last_snapshot["sha256"], "abc123")


if __name__ == "__main__":
    unittest.main()
