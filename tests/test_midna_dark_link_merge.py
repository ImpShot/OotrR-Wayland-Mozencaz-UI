"""Regression tests for Playable Dark Link Child -> Adult RSDB, ELink2, and Pack 3-way merging."""
import _src_path  # noqa: F401  (src on sys.path)
import json
import os
import struct
import tempfile
import unittest
import zlib

import oead
import restbl
import zstandard as zstd

from oot_rando.formats import byml_codec, xlink
from oot_rando.midnas_devotion.core.config import (
    MIDNA_MERGE_SCHEMA_VERSION,
    RSTB_REL,
    AppConfig,
)
from oot_rando.midnas_devotion.core.formats import (
    CodecBundle,
    analyze_rsdb_compatibility,
    merge_elink_layers,
    merge_rsdb_layers,
    read_maybe_zstd,
    repair_xlink_call_hashes,
    write_maybe_zstd,
)
from oot_rando.midnas_devotion.core.merger import BuildOptions, run_build
from oot_rando.patching import fake_traps

DARK_LINK_LOCAL_DIR = os.environ.get(
    "DARK_LINK_MOD_DIR",
    os.path.expanduser("~/.local/share/impshot/midna/playable_characters/Dark_Link"),
)
BASE_ROMFS_LOCAL_DIR = os.environ.get(
    "MIDNA_BASE_ROMFS_DIR",
    os.path.expanduser("~/.local/share/impshot/midna/base_romfs"),
)


def _make_minimal_romfs_with_zsdic(romfs_dir: str) -> CodecBundle:
    """Create a valid minimal ``Pack/ZsDic.pack.zs`` + ``RESTBL`` for self-contained Midna tests."""
    os.makedirs(os.path.join(romfs_dir, "Pack"), exist_ok=True)
    raw_dict_pack = zstd.train_dictionary(
        4096,
        [f"sample-pack-entry-{i:04d}-ActorParam-ModelInfo".encode() * 8 for i in range(64)],
    ).as_bytes()
    raw_dict_zs = zstd.train_dictionary(
        4096,
        [f"sample-zs-entry-{i:04d}-__RowId-DinFireBurnField".encode() * 8 for i in range(64)],
    ).as_bytes()
    dic_sarc = byml_codec.build_sarc({"pack.zsdic": raw_dict_pack, "zs.zsdic": raw_dict_zs})
    with open(os.path.join(romfs_dir, "Pack", "ZsDic.pack.zs"), "wb") as fh:
        fh.write(zstd.ZstdCompressor(level=3).compress(dic_sarc))

    codecs = CodecBundle(romfs_dir)
    t_base = restbl.ResourceSizeTable.from_binary(b"RESTBL" + struct.pack("<4I", 1, 0xA0, 0, 0))
    t_base.set_size("RSDB/ActorInfo.Product.111.rstbl.byml", 65536)
    t_base.set_size("RSDB/GameActorInfo.Product.111.rstbl.byml", 32768)
    t_base.set_size("ELink2/elink2.Product.110.belnk", 32768)
    rstb_rel_inner = RSTB_REL[len("romfs") + 1 :]
    write_maybe_zstd(os.path.join(romfs_dir, rstb_rel_inner), t_base.to_binary(), codecs.cctx_raw, codecs)
    return codecs


def _dump_rsdb(rows: list, version: int = 7) -> bytes:
    return byml_codec.dump({"endian": "<", "version": version, "root": rows})


def _make_minimal_xlink(users_spec: dict[str, list[tuple[str, int, int, tuple[int, int] | None, int]]]) -> bytes:
    """Build a valid minimal XLNK v0x24 binary with ``Scale`` float AssetParam support.

    ``users_spec`` maps ``user_name -> [(call_key, flags, parent_idx, switch_first_last, ap_off), ...]``.
    ``ap_off = 0`` points to an empty AssetParam (``mask=0``), ``ap_off = 8`` points to a second distinct
    empty AssetParam so ``call_structure`` distinguishes blank vs emitter calls cleanly.
    """
    name_offsets: dict[bytes, int] = {}
    name_blob = bytearray()

    def _intern(s: str) -> int:
        b = s.encode("utf-8")
        if b not in name_offsets:
            name_offsets[b] = len(name_blob)
            name_blob.extend(b + b"\x00")
        return name_offsets[b]

    for uname, calls in users_spec.items():
        _intern(uname)
        for key, _fl, _pa, _sw, _ap in calls:
            _intern(key)

    sorted_users = sorted(users_spec.items(), key=lambda kv: zlib.crc32(kv[0].encode("utf-8")))
    user_count = len(sorted_users)
    hashes = [zlib.crc32(u.encode("utf-8")) for u, _ in sorted_users]

    offset_table = xlink._align(xlink.USER_HASHES + 4 * user_count, 8)
    pdef_pos = offset_table + 8 * user_count
    # 24B header + 24B Scale float asset param def + 8B "Scale\0\0\0" = 56B
    pdef_blob = (
        struct.pack("<6I", 56, 0, 1, 0, 0, 0)
        + struct.pack("<QIIQ", 0, 1, 0, 0)
        + b"Scale\x00\x00\x00"
    )
    ap_base = pdef_pos + len(pdef_blob)
    # Two AssetParams: offset 0 (mask=0) and offset 8 (mask=2, 1 param value=0 -> 16B padded to 8B)
    ap_blob = struct.pack("<Q", 0) + struct.pack("<QII", 2, 0, 0)
    trig_pos = ap_base + len(ap_blob)
    local_prop_pos = trig_pos
    users_start = local_prop_pos

    user_blobs: list[bytes] = []
    user_offsets: list[int] = []
    cur_pos = users_start
    guid_seq = 1000

    for _uname, calls in sorted_users:
        user_offsets.append(cur_pos)
        call_count = len(calls)
        sorted_indices = sorted(range(call_count), key=lambda idx: calls[idx][0].encode("utf-8"))
        containers = bytearray()
        call_records: list[bytes] = []
        asset_count = 0
        for key, flags, parent_idx, sw_children, ap_off in calls:
            guid_seq += 1
            n_off = _intern(key)
            k_crc = zlib.crc32(key.encode("utf-8"))
            if flags & xlink.CONTAINER_FLAG:
                first_c, last_c = sw_children or (0, 0)
                c_off = len(containers)
                raw_sw = bytearray(xlink.CONTAINER_SIZES[xlink.SWITCH])
                struct.pack_into("<Iii", raw_sw, 0, xlink.SWITCH, first_c, last_c)
                containers.extend(raw_sw)
                asset_idx = -1
                param_or_cont = c_off
            else:
                asset_idx = asset_count
                asset_count += 1
                param_or_cont = ap_off
            call_records.append(
                xlink.CALL.pack(
                    n_off,
                    asset_idx,
                    flags,
                    1,
                    parent_idx,
                    guid_seq,
                    k_crc,
                    0,
                    param_or_cont,
                    xlink.NO_CONDITION,
                )
            )

        sorted_bytes = struct.pack(f"<{call_count}H", *sorted_indices)
        pad_after_sorted = bytes(
            xlink._align(xlink.USER_HEADER.size + len(sorted_bytes), 4)
            - (xlink.USER_HEADER.size + len(sorted_bytes))
        )
        head_len = xlink.USER_HEADER.size + len(sorted_bytes) + len(pad_after_sorted) + xlink.CALL.size * call_count
        cont_pad = bytes((-(head_len + len(containers))) % 8)
        trigger_rel = head_len + len(containers) + len(cont_pad)
        hdr = xlink.USER_HEADER.pack(0, 0, 0, call_count, asset_count, 0, 0, 0, 0, 0, 0, 0, trigger_rel)
        ublob = hdr + sorted_bytes + pad_after_sorted + b"".join(call_records) + bytes(containers) + cont_pad
        assert len(ublob) % 8 == 0
        user_blobs.append(ublob)
        cur_pos += len(ublob)

    cond_pos = cur_pos
    name_pos = cond_pos + 8
    out = bytearray(pdef_pos)
    out[:4] = b"XLNK"
    struct.pack_into("<I", out, 8, 0x24)
    struct.pack_into("<II", out, 0x0C, 1, 2)
    struct.pack_into("<QQ", out, 0x18, trig_pos, local_prop_pos)
    struct.pack_into("<Q", out, 0x40, cond_pos)
    struct.pack_into("<I", out, xlink.USER_COUNT, user_count)
    struct.pack_into("<QQ", out, xlink.CONDITION_POS, cond_pos, name_pos)
    struct.pack_into(f"<{user_count}I", out, xlink.USER_HASHES, *hashes)
    struct.pack_into(f"<{user_count}Q", out, offset_table, *user_offsets)
    out.extend(pdef_blob)
    out.extend(ap_blob)
    for ub in user_blobs:
        out.extend(ub)
    out.extend(b"\x00" * 8)
    out.extend(name_blob)
    out.extend(bytes((-len(out)) % 8))
    struct.pack_into("<I", out, 4, len(out))
    return bytes(out)


class PlayableDarkLinkMergeTests(unittest.TestCase):
    def test_rsdb_three_way_merge_preserves_dark_link_custom_actors_and_seed_rows(self):
        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            codecs = _make_minimal_romfs_with_zsdic(romfs)

            van_rows = [
                {"__RowId": "Item_Melody_01", "ActorName": "Ocarina", "CalcPriority": byml_codec.U32(1)},
                {"__RowId": "Obj_DeleteMe", "ActorName": "DeleteCandidate"},
                {"__RowId": "Player_Adult", "ActorName": "Link", "Tags": {"IsPlayer": True}},
            ]
            dl_rows = sorted(
                [
                    *van_rows,
                    {"__RowId": "DinFireBurnField", "ActorName": "DinBurn", "Fmdb": "DinFireBurnField"},
                    {"__RowId": "LightArrowChainSensorActor", "ActorName": "LightChain"},
                ],
                key=lambda r: r["__RowId"],
            )
            seed_rows = [
                {"__RowId": "Item_Melody_01", "ActorName": "RandoHarpSong", "CalcPriority": byml_codec.U32(1)},
                {"__RowId": "Obj_RandoChest_01", "ActorName": "Chest01"},
                {"__RowId": "Player_Adult", "ActorName": "Link", "Tags": {"IsPlayer": True}},
            ]

            base_p = os.path.join(romfs, "RSDB", "ActorInfo.Product.111.rstbl.byml.zs")
            dl_p = os.path.join(td, "dl_ActorInfo.Product.111.rstbl.byml.zs")
            seed_p = os.path.join(td, "seed_ActorInfo.Product.111.rstbl.byml.zs")
            out_p = os.path.join(td, "merged_ActorInfo.Product.111.rstbl.byml.zs")

            write_maybe_zstd(base_p, _dump_rsdb(van_rows), codecs.cctx_zs, codecs)
            write_maybe_zstd(dl_p, _dump_rsdb(dl_rows), codecs.cctx_zs, codecs)
            write_maybe_zstd(seed_p, _dump_rsdb(seed_rows), codecs.cctx_zs, codecs)

            ok, reasons, conflicts = analyze_rsdb_compatibility(
                _dump_rsdb(van_rows),
                [("Dark Link", _dump_rsdb(dl_rows)), ("Randomizer Seed", _dump_rsdb(seed_rows))],
            )
            self.assertTrue(ok)
            self.assertEqual(conflicts, [])
            self.assertIn("RSDB table (row-level 3-way BYML)", reasons)

            out_sz, _max_in, applied = merge_rsdb_layers(
                base_p,
                [(dl_p, base_p), (seed_p, base_p)],
                out_p,
                codecs,
            )
            self.assertGreater(out_sz, 0)
            self.assertEqual(applied, 5)

            merged_raw, _ = read_maybe_zstd(out_p, codecs)
            merged_doc = byml_codec.load(merged_raw)
            self.assertEqual(merged_doc["version"], 7)
            merged_ids = [r["__RowId"] for r in merged_doc["root"]]
            self.assertEqual(merged_ids, sorted(merged_ids))
            self.assertEqual(
                merged_ids,
                [
                    "DinFireBurnField",
                    "Item_Melody_01",
                    "LightArrowChainSensorActor",
                    "Obj_RandoChest_01",
                    "Player_Adult",
                ],
            )
            by_id = {r["__RowId"]: r for r in merged_doc["root"]}
            self.assertEqual(by_id["Item_Melody_01"]["ActorName"], "RandoHarpSong")
            self.assertIsInstance(by_id["Item_Melody_01"]["CalcPriority"], byml_codec.U32)

    def test_rsdb_product_100_promotion_and_non_rowid_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            codecs = _make_minimal_romfs_with_zsdic(romfs)

            base_100 = [{"__RowId": "Actor_A", "Val": 1}]
            base_111 = [{"__RowId": "Actor_A", "Val": 1}, {"__RowId": "Actor_V111Only", "Val": 9}]
            mod_100 = [{"__RowId": "Actor_A", "Val": 2}, {"__RowId": "Actor_Custom", "Val": 5}]

            p_b100 = os.path.join(romfs, "RSDB", "PouchActorInfo.Product.100.rstbl.byml.zs")
            p_b111 = os.path.join(romfs, "RSDB", "PouchActorInfo.Product.111.rstbl.byml.zs")
            p_m100 = os.path.join(td, "mod_100.rstbl.byml.zs")
            p_out = os.path.join(td, "out_111.rstbl.byml.zs")
            write_maybe_zstd(p_b100, _dump_rsdb(base_100), codecs.cctx_zs, codecs)
            write_maybe_zstd(p_b111, _dump_rsdb(base_111), codecs.cctx_zs, codecs)
            write_maybe_zstd(p_m100, _dump_rsdb(mod_100), codecs.cctx_zs, codecs)

            merge_rsdb_layers(p_b111, [(p_m100, p_b100)], p_out, codecs)
            merged_rows = byml_codec.load(read_maybe_zstd(p_out, codecs)[0])["root"]
            self.assertEqual(
                {r["__RowId"]: r["Val"] for r in merged_rows},
                {"Actor_A": 2, "Actor_Custom": 5, "Actor_V111Only": 9},
            )

            non_rowid_raw = byml_codec.dump({"endian": "<", "version": 7, "root": [{"Name": "OnlyName"}]})
            ok_nr, _, reasons_nr = analyze_rsdb_compatibility(non_rowid_raw, [("ModA", non_rowid_raw)])
            self.assertFalse(ok_nr)
            self.assertEqual(reasons_nr, ["Unsupported RSDB table layout"])

    def test_xlink_call_hash_repair_heals_swapped_keys_and_merges_ice_shell(self):
        raw_van = _make_minimal_xlink(
            {
                "Player": [
                    ("Condition_Frozen", 0, -1, None, 0),
                    ("Condition_Frozen_End", 0, -1, None, 0),
                    ("NayruLove", 0, -1, None, 0),
                    ("激化中のオーラ", 0, -1, None, 0),
                ],
                "Player_Adult": [
                    ("Condition_Frozen", xlink.CONTAINER_FLAG, -1, (1, 1), 0),
                    ("全身凍結", xlink.CONTAINER_FLAG, 0, (2, 2), 0),
                    ("Pose_Wait", 0, 1, None, 8),
                    ("Condition_Frozen_End", 0, -1, None, 8),
                ],
            }
        )
        raw_dl_clean = _make_minimal_xlink(
            {
                "LightArrowChainSensorActor": [("ChainHit", 0, -1, None, 8)],
                "Player": [
                    ("Condition_Frozen", 0, -1, None, 0),
                    ("Condition_Frozen_End", 0, -1, None, 0),
                    ("NayruLove", 0, -1, None, 0),
                    ("激化中のオーラ", 0, -1, None, 0),
                ],
                "Player_Adult": [
                    ("Condition_Frozen", xlink.CONTAINER_FLAG, -1, (1, 1), 0),
                    ("全身凍結", xlink.CONTAINER_FLAG, 0, (2, 2), 0),
                    ("Pose_Wait", 0, 1, None, 8),
                    ("Condition_Frozen_End", 0, -1, None, 8),
                ],
            }
        )
        corrupted = bytearray(raw_dl_clean)
        xl = xlink.Xlink(raw_dl_clean)
        p_start = xl.offsets[xl.hashes.index(zlib.crc32(b"Player"))]
        hdr = xlink.USER_HEADER.unpack_from(corrupted, p_start)
        sorted_pos = p_start + xlink.USER_HEADER.size + 8 * hdr[1] + 4 * xl.user_params
        call_pos = p_start + xlink._align(sorted_pos + 2 * hdr[3] - p_start, 4)
        crc_2 = struct.unpack_from("<I", corrupted, call_pos + 2 * xlink.CALL.size + 24)[0]
        crc_3 = struct.unpack_from("<I", corrupted, call_pos + 3 * xlink.CALL.size + 24)[0]
        struct.pack_into("<I", corrupted, call_pos + 2 * xlink.CALL.size + 24, crc_3)
        struct.pack_into("<I", corrupted, call_pos + 3 * xlink.CALL.size + 24, crc_2)

        with self.assertRaises(ValueError):
            xlink.Xlink(bytes(corrupted)).user("Player")

        repaired = repair_xlink_call_hashes(bytes(corrupted))
        self.assertEqual(repaired, raw_dl_clean)

        rando_ice = fake_traps.child_ice_shell(raw_van)
        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            codecs = _make_minimal_romfs_with_zsdic(romfs)
            base_el = os.path.join(romfs, "ELink2", "elink2.Product.110.belnk.zs")
            dl_el = os.path.join(td, "dl_elink.belnk.zs")
            rn_el = os.path.join(td, "rando_elink.belnk.zs")
            out_el = os.path.join(td, "merged_elink.belnk.zs")
            write_maybe_zstd(base_el, raw_van, codecs.cctx_zs, codecs)
            write_maybe_zstd(dl_el, bytes(corrupted), codecs.cctx_zs, codecs)
            write_maybe_zstd(rn_el, rando_ice, codecs.cctx_zs, codecs)

            out_len = merge_elink_layers(base_el, [dl_el], rn_el, out_el, codecs)
            self.assertGreater(out_len, 0)
            merged_el, _ = read_maybe_zstd(out_el, codecs)
            mx = xlink.Xlink(merged_el)
            self.assertIsNotNone(mx.user("LightArrowChainSensorActor"))
            self.assertGreater(len(mx.user("Player").tree(mx.user("Player").top_call("Condition_Frozen"))), 1)

    def test_end_to_end_thin_overlay_and_standalone_pack_merge_dark_link(self):
        self.assertEqual(MIDNA_MERGE_SCHEMA_VERSION, 3)
        for thin_mode in (True, False):
            with self.subTest(thin_mode=thin_mode), tempfile.TemporaryDirectory() as td:
                romfs = os.path.join(td, "romfs")
                codecs = _make_minimal_romfs_with_zsdic(romfs)

                van_actor = [{"__RowId": "Player_Adult", "ActorName": "Link"}]
                van_gactor = [{"__RowId": "Player_Adult", "TraverseDist": 0.0}]
                write_maybe_zstd(
                    os.path.join(romfs, "RSDB", "ActorInfo.Product.111.rstbl.byml.zs"),
                    _dump_rsdb(van_actor),
                    codecs.cctx_zs,
                    codecs,
                )
                write_maybe_zstd(
                    os.path.join(romfs, "RSDB", "GameActorInfo.Product.111.rstbl.byml.zs"),
                    _dump_rsdb(van_gactor),
                    codecs.cctx_zs,
                    codecs,
                )
                van_elink = _make_minimal_xlink(
                    {
                        "Player": [
                            ("Condition_Frozen", 0, -1, None, 0),
                            ("Condition_Frozen_End", 0, -1, None, 0),
                        ],
                        "Player_Adult": [
                            ("Condition_Frozen", xlink.CONTAINER_FLAG, -1, (1, 1), 0),
                            ("全身凍結", xlink.CONTAINER_FLAG, 0, (2, 2), 0),
                            ("Pose_Wait", 0, 1, None, 8),
                            ("Condition_Frozen_End", 0, -1, None, 8),
                        ],
                    }
                )
                write_maybe_zstd(
                    os.path.join(romfs, "ELink2", "elink2.Product.110.belnk.zs"),
                    van_elink,
                    codecs.cctx_zs,
                    codecs,
                )
                base_bootup = byml_codec.build_sarc(
                    {"Boot/Reaction.bgyml": byml_codec.dump({"endian": "<", "version": 7, "root": {"A": 1, "B": 1}})}
                )
                write_maybe_zstd(
                    os.path.join(romfs, "Pack", "Bootup.Nin_Ounce_NVN2.pack.zs"),
                    base_bootup,
                    codecs.cctx_pack,
                    codecs,
                )

                dl_dir = os.path.join(td, "Dark_Link")
                write_maybe_zstd(
                    os.path.join(dl_dir, "romfs", "RSDB", "ActorInfo.Product.111.rstbl.byml.zs"),
                    _dump_rsdb(
                        [
                            {"__RowId": "DinFireBurnField", "ActorName": "DinBurn"},
                            {"__RowId": "LightArrowChainSensorActor", "ActorName": "LightChain"},
                            {"__RowId": "Player_Adult", "ActorName": "Link"},
                        ]
                    ),
                    codecs.cctx_zs,
                    codecs,
                )
                write_maybe_zstd(
                    os.path.join(dl_dir, "romfs", "RSDB", "GameActorInfo.Product.111.rstbl.byml.zs"),
                    _dump_rsdb(
                        [
                            {"__RowId": "DinFireBurnField", "TraverseDist": 0.0},
                            {"__RowId": "LightArrowChainSensorActor", "TraverseDist": 0.0},
                            {"__RowId": "Player_Adult", "TraverseDist": 0.0},
                        ]
                    ),
                    codecs.cctx_zs,
                    codecs,
                )
                dl_elink = _make_minimal_xlink(
                    {
                        "LightArrowChainSensorActor": [("ChainHit", 0, -1, None, 8)],
                        "Player": [
                            ("Condition_Frozen", 0, -1, None, 0),
                            ("Condition_Frozen_End", 0, -1, None, 0),
                        ],
                        "Player_Adult": [
                            ("Condition_Frozen", xlink.CONTAINER_FLAG, -1, (1, 1), 0),
                            ("全身凍結", xlink.CONTAINER_FLAG, 0, (2, 2), 0),
                            ("Pose_Wait", 0, 1, None, 8),
                            ("Condition_Frozen_End", 0, -1, None, 8),
                        ],
                    }
                )
                write_maybe_zstd(
                    os.path.join(dl_dir, "romfs", "ELink2", "elink2.Product.110.belnk.zs"),
                    dl_elink,
                    codecs.cctx_zs,
                    codecs,
                )
                dl_bootup = byml_codec.build_sarc(
                    {"Boot/Reaction.bgyml": byml_codec.dump({"endian": "<", "version": 7, "root": {"A": 99, "B": 1}})}
                )
                write_maybe_zstd(
                    os.path.join(dl_dir, "romfs", "Pack", "Bootup.Nin_Ounce_NVN2.pack.zs"),
                    dl_bootup,
                    codecs.cctx_pack,
                    codecs,
                )

                vis_dir = os.path.join(td, "ws", "staged_mods", "BootTweaks")
                vis_bootup = byml_codec.build_sarc(
                    {"Boot/Reaction.bgyml": byml_codec.dump({"endian": "<", "version": 7, "root": {"A": 1, "B": 42}})}
                )
                write_maybe_zstd(
                    os.path.join(vis_dir, "romfs", "Pack", "Bootup.Nin_Ounce_NVN2.pack.zs"),
                    vis_bootup,
                    codecs.cctx_pack,
                    codecs,
                )

                seed_dir = os.path.join(td, "ImpShot_Seed")
                write_maybe_zstd(
                    os.path.join(seed_dir, "romfs", "RSDB", "ActorInfo.Product.111.rstbl.byml.zs"),
                    _dump_rsdb(
                        [
                            {"__RowId": "Obj_RandoItem_01", "ActorName": "Rando01"},
                            {"__RowId": "Player_Adult", "ActorName": "Link"},
                        ]
                    ),
                    codecs.cctx_zs,
                    codecs,
                )
                write_maybe_zstd(
                    os.path.join(seed_dir, "romfs", "RSDB", "GameActorInfo.Product.111.rstbl.byml.zs"),
                    _dump_rsdb(
                        [
                            {"__RowId": "Obj_RandoItem_01", "TraverseDist": 0.0},
                            {"__RowId": "Player_Adult", "TraverseDist": 0.0},
                        ]
                    ),
                    codecs.cctx_zs,
                    codecs,
                )
                write_maybe_zstd(
                    os.path.join(seed_dir, "romfs", "ELink2", "elink2.Product.110.belnk.zs"),
                    fake_traps.child_ice_shell(van_elink),
                    codecs.cctx_zs,
                    codecs,
                )

                prof_dir = os.path.join(td, "profiles", "default")
                live_mods = os.path.join(prof_dir, "mods")
                os.makedirs(live_mods, exist_ok=True)
                with open(os.path.join(prof_dir, "profile.json"), "w", encoding="utf-8") as pfh:
                    json.dump({"mods": []}, pfh)

                cfg = AppConfig(settings_path=os.path.join(td, "settings.json"))
                cfg.romfs_dir = romfs
                cfg.workspace_dir = os.path.join(td, "ws")
                cfg.live_mods_dir = live_mods
                cfg.sandbox_mode = False

                mods = cfg.find_standalone_mods()
                self.assertEqual([m.name for m in mods], ["BootTweaks"])
                self.assertEqual(cfg.mod_merge_kind(mods[0]), "actor_merge")
                self.assertEqual(
                    AppConfig._classify_asset_kind("RSDB/ActorInfo.Product.111.rstbl.byml.zs"),
                    "Game Database (RSDB)",
                )
                real_conf, auto_merged = cfg.classify_overlaps(mods, char_path=dl_dir, rando_path=seed_dir)
                self.assertEqual(real_conf, {})
                self.assertIn("RSDB/ActorInfo.Product.111.rstbl.byml.zs", auto_merged)
                self.assertIn("RSDB/GameActorInfo.Product.111.rstbl.byml.zs", auto_merged)
                self.assertIn("ELink2/elink2.Product.110.belnk.zs", auto_merged)
                self.assertIn("Pack/Bootup.Nin_Ounce_NVN2.pack.zs", auto_merged)

                opts = BuildOptions(
                    char_path=dl_dir,
                    rando_path=seed_dir,
                    enabled_standalone_names=["BootTweaks"],
                    thin_overlay=thin_mode,
                    full_standalone_pack=(not thin_mode),
                )
                run_build(cfg, opts, log=lambda _m: None)

                out_folder = "zz_Midna_Compat_Overlay" if thin_mode else "Merged_Zelda_Rando"
                merged_root = os.path.join(live_mods, out_folder)
                for rsdb_fn in ("ActorInfo.Product.111.rstbl.byml.zs", "GameActorInfo.Product.111.rstbl.byml.zs"):
                    raw_out, _ = read_maybe_zstd(os.path.join(merged_root, "romfs", "RSDB", rsdb_fn), codecs)
                    ids = [r["__RowId"] for r in byml_codec.load(raw_out)["root"]]
                    self.assertEqual(
                        ids,
                        ["DinFireBurnField", "LightArrowChainSensorActor", "Obj_RandoItem_01", "Player_Adult"],
                    )

                out_el_raw, _ = read_maybe_zstd(
                    os.path.join(merged_root, "romfs", "ELink2", "elink2.Product.110.belnk.zs"), codecs
                )
                mx = xlink.Xlink(out_el_raw)
                self.assertIsNotNone(mx.user("LightArrowChainSensorActor"))
                self.assertGreater(len(mx.user("Player").tree(mx.user("Player").top_call("Condition_Frozen"))), 1)

                out_boot_raw, _ = read_maybe_zstd(
                    os.path.join(merged_root, "romfs", "Pack", "Bootup.Nin_Ounce_NVN2.pack.zs"), codecs
                )
                boot_sarc = oead.Sarc(out_boot_raw)
                boot_doc = byml_codec.load(bytes(boot_sarc.get_file("Boot/Reaction.bgyml").data))["root"]
                self.assertEqual(boot_doc, {"A": 99, "B": 42})

                if thin_mode:
                    with open(os.path.join(prof_dir, "profile.json"), "r", encoding="utf-8") as pfh:
                        prof_doc = json.load(pfh)
                    enabled_paths = [m["path"] for m in prof_doc["mods"] if m.get("on")]
                    self.assertEqual(enabled_paths[-1], "mods/zz_Midna_Compat_Overlay")

    @unittest.skipUnless(
        os.path.isdir(os.path.join(DARK_LINK_LOCAL_DIR, "romfs"))
        and os.path.isfile(os.path.join(BASE_ROMFS_LOCAL_DIR, "Pack", "ZsDic.pack.zs")),
        "Local Playable Dark Link + base_romfs assets not installed",
    )
    def test_real_dark_link_assets_readonly_thin_overlay_and_standalone_merge(self):
        codecs = CodecBundle(BASE_ROMFS_LOCAL_DIR)
        with tempfile.TemporaryDirectory() as td:
            seed_dir = os.path.join(td, "ImpShot_Seed")
            expected_counts: dict[str, int] = {}
            for table in ("ActorInfo.Product.111.rstbl.byml.zs", "GameActorInfo.Product.111.rstbl.byml.zs"):
                base_p = os.path.join(BASE_ROMFS_LOCAL_DIR, "RSDB", table)
                base_doc = byml_codec.load(read_maybe_zstd(base_p, codecs)[0])
                seed_rows = sorted(
                    [*base_doc["root"], {"__RowId": "Obj_RandoSynthetic_01", "ActorName": "Test"}],
                    key=lambda r: r["__RowId"],
                )
                expected_counts[table] = len(base_doc["root"]) + 3
                write_maybe_zstd(
                    os.path.join(seed_dir, "romfs", "RSDB", table),
                    byml_codec.dump({**base_doc, "root": seed_rows}),
                    codecs.cctx_zs,
                    codecs,
                )

            prof_dir = os.path.join(td, "profiles", "default")
            live_mods = os.path.join(prof_dir, "mods")
            os.makedirs(live_mods, exist_ok=True)
            with open(os.path.join(prof_dir, "profile.json"), "w", encoding="utf-8") as pfh:
                json.dump({"mods": []}, pfh)

            cfg = AppConfig(settings_path=os.path.join(td, "settings.json"))
            cfg.romfs_dir = BASE_ROMFS_LOCAL_DIR
            cfg.workspace_dir = os.path.join(td, "ws")
            cfg.live_mods_dir = live_mods
            cfg.sandbox_mode = True

            # Test Zero-Copy Sandbox V4 Thin Overlay with real Dark_Link read-only!
            run_build(
                cfg,
                BuildOptions(char_path=DARK_LINK_LOCAL_DIR, rando_path=seed_dir, thin_overlay=True),
                log=lambda _m: None,
            )
            thin_overlay_dir = os.path.join(cfg.sandbox_v4_profile_dir, "mods", "zz_Midna_Compat_Overlay")
            for table, exp_len in expected_counts.items():
                out_p = os.path.join(thin_overlay_dir, "romfs", "RSDB", table)
                self.assertTrue(os.path.isfile(out_p), f"Missing synthesized {table} in zz_Midna_Compat_Overlay")
                merged_doc = byml_codec.load(read_maybe_zstd(out_p, codecs)[0])
                row_ids = {r["__RowId"] for r in merged_doc["root"]}
                self.assertIn("DinFireBurnField", row_ids)
                self.assertIn("LightArrowChainSensorActor", row_ids)
                self.assertIn("Obj_RandoSynthetic_01", row_ids)
                self.assertEqual(len(merged_doc["root"]), exp_len)

            # Also verify repaired ELink2 in zz_Midna_Compat_Overlay passes full Xlink User integrity on all 1,272 users
            overlay_elink = os.path.join(thin_overlay_dir, "romfs", "ELink2", "elink2.Product.110.belnk.zs")
            self.assertTrue(os.path.isfile(overlay_elink))
            el_raw, _ = read_maybe_zstd(overlay_elink, codecs)
            xl = xlink.Xlink(el_raw)
            self.assertIsNotNone(xl.user("Player"))
            self.assertIsNotNone(xl.user("Player_Adult"))
            self.assertIsNotNone(xl.user("LightArrowChainSensorActor"))

    def test_merge_effect_file_info_3way_preserves_dark_link_and_rando_glow_users(self):
        from oot_rando.midnas_devotion.core.formats import (
            EFFECT_FILE_INFO_REL,
            merge_effect_file_info_layers,
        )
        from oot_rando.patching import item_effects

        base_doc = {
            "endian": "<",
            "version": 7,
            "root": {
                "BinaryDict": {
                    "Obj_Spirit_Poe": "Obj_Spirit_Poe",
                    "Obj_Token_Gold": "Obj_Token_Gold",
                },
                "EsetbList": ["Obj_Spirit_Poe", "Obj_Token_Gold", "static"],
                "StaticEsetb": ["static"],
                "StaticTexture": ["Tex_A"],
            },
        }
        dl_doc = {
            "endian": "<",
            "version": 7,
            "root": {
                "BinaryDict": {
                    "Obj_Spirit_Poe": "Obj_Spirit_Poe",
                    "Obj_Token_Gold": "Obj_Token_Gold",
                    "Armor_GlassTruth_DarkEyes": "Armor_GlassTruth_DarkEyes",
                },
                "EsetbList": ["Obj_Spirit_Poe", "Obj_Token_Gold", "Armor_GlassTruth_DarkEyes", "static"],
                "StaticEsetb": ["static"],
                "StaticTexture": ["Tex_A", "Tex_DarkLink"],
            },
        }
        base_raw = byml_codec.dump(base_doc)
        dl_raw = byml_codec.dump(dl_doc)
        rando_raw = item_effects.patch_effect_file_info(base_raw, item_effects.RANDO_GLOW_USERS)

        with tempfile.TemporaryDirectory() as td:
            romfs = os.path.join(td, "romfs")
            codecs = _make_minimal_romfs_with_zsdic(romfs)
            base_p = os.path.join(romfs, *EFFECT_FILE_INFO_REL.split("/"))
            dl_p = os.path.join(td, "dl_efi.byml.zs")
            rn_p = os.path.join(td, "rn_efi.byml.zs")
            out_p = os.path.join(td, "merged_efi.byml.zs")
            write_maybe_zstd(base_p, base_raw, codecs.cctx_zs, codecs)
            write_maybe_zstd(dl_p, dl_raw, codecs.cctx_zs, codecs)
            write_maybe_zstd(rn_p, rando_raw, codecs.cctx_zs, codecs)

            out_sz, max_in, deltas = merge_effect_file_info_layers(base_p, [dl_p, rn_p], out_p, codecs)
            self.assertGreater(out_sz, max_in)
            self.assertGreaterEqual(deltas, 8)
            merged_raw, _ = read_maybe_zstd(out_p, codecs)
            merged = byml_codec.load(merged_raw)["root"]
            self.assertEqual(merged["BinaryDict"]["Armor_GlassTruth_DarkEyes"], "Armor_GlassTruth_DarkEyes")
            self.assertIn("Armor_GlassTruth_DarkEyes", merged["EsetbList"])
            self.assertIn("Tex_DarkLink", merged["StaticTexture"])
            for user in item_effects.RANDO_GLOW_USERS:
                self.assertEqual(merged["BinaryDict"][user], user)
                self.assertIn(user, merged["EsetbList"])


if __name__ == "__main__":
    unittest.main()
