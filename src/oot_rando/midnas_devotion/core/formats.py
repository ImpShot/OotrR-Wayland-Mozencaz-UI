"""Nintendo Switch binary format parsers, Zstd dictionary codecs, and N-way mod mergers.

Supports Longshot's ``ZsDic.pack.zs`` dictionaries, SARC/BLARC archives, BNTX
texture containers, BARS/AMTA audio tables, Havok cloth stripping for swapped
NPC actors, and RESTBL size-table merging.
"""
from __future__ import annotations

import io
import os
import re
import struct
import zlib
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import byml
import oead
import zstandard as zstd

from oot_rando.formats import byml_codec, msbt, xlink

BARS_EXTS = (".bars.zs", ".bars")
RSDB_EXTS = (".rstbl.byml.zs", ".rstbl.byml", ".byml.zs", ".byml")


import threading


class _ThreadLocalDecompressor:
    """Thread-safe wrapper giving each thread its own zstd.ZstdDecompressor C context."""

    def __init__(self, dict_bytes: Optional[bytes] = None) -> None:
        self._dict_bytes = dict_bytes
        self._tls = threading.local()

    def _instance(self) -> zstd.ZstdDecompressor:
        inst = getattr(self._tls, "dctx", None)
        if inst is None:
            if self._dict_bytes is not None:
                zdict = zstd.ZstdCompressionDict(self._dict_bytes)
                self._tls.zdict = zdict
                inst = zstd.ZstdDecompressor(dict_data=zdict)
            else:
                inst = zstd.ZstdDecompressor()
            self._tls.dctx = inst
        return inst

    def decompress(self, data: bytes, *args, **kwargs) -> bytes:
        return self._instance().decompress(data, *args, **kwargs)

    def stream_reader(self, source, *args, **kwargs):
        return self._instance().stream_reader(source, *args, **kwargs)


class _ThreadLocalCompressor:
    """Thread-safe wrapper giving each thread its own zstd.ZstdCompressor C context."""

    def __init__(self, level: int = 10, dict_bytes: Optional[bytes] = None) -> None:
        self._level = level
        self._dict_bytes = dict_bytes
        self._tls = threading.local()

    def _instance(self) -> zstd.ZstdCompressor:
        inst = getattr(self._tls, "cctx", None)
        if inst is None:
            if self._dict_bytes is not None:
                zdict = zstd.ZstdCompressionDict(self._dict_bytes)
                self._tls.zdict = zdict
                inst = zstd.ZstdCompressor(level=self._level, dict_data=zdict)
            else:
                inst = zstd.ZstdCompressor(level=self._level)
            self._tls.cctx = inst
        return inst

    def compress(self, data: bytes) -> bytes:
        return self._instance().compress(data)


class CodecBundle:
    """Loads Longshot ZsDic dictionaries once and provides thread-safe Zstd codecs indexed by dict_id."""

    def __init__(self, romfs_dir: str) -> None:
        self.dctx_raw = _ThreadLocalDecompressor(None)
        self.cctx_raw = _ThreadLocalCompressor(level=10, dict_bytes=None)

        zs_dic_path = os.path.join(romfs_dir, "Pack", "ZsDic.pack.zs")
        with open(zs_dic_path, "rb") as f:
            raw_dic = f.read()
        try:
            sarc_bytes = self.dctx_raw.decompress(raw_dic)
        except zstd.ZstdError:
            with self.dctx_raw.stream_reader(io.BytesIO(raw_dic)) as reader:
                sarc_bytes = reader.read()
        dic_sarc = oead.Sarc(sarc_bytes)

        pack_entry = dic_sarc.get_file("pack.zsdic")
        zs_entry = dic_sarc.get_file("zs.zsdic")
        if pack_entry is None or zs_entry is None:
            raise ValueError("ZsDic.pack.zs is missing pack.zsdic or zs.zsdic")
        pack_bytes = bytes(pack_entry.data)
        zs_bytes = bytes(zs_entry.data)

        self.dctx_pack = _ThreadLocalDecompressor(pack_bytes)
        self.cctx_pack = _ThreadLocalCompressor(level=10, dict_bytes=pack_bytes)
        self.dctx_zs = _ThreadLocalDecompressor(zs_bytes)
        self.cctx_zs = _ThreadLocalCompressor(level=10, dict_bytes=zs_bytes)
        self.dctx_bcett: Optional[_ThreadLocalDecompressor] = None
        self.cctx_bcett: Optional[_ThreadLocalCompressor] = None
        bcett_entry = dic_sarc.get_file("bcett.byml.zsdic")
        if bcett_entry is not None:
            bcett_bytes = bytes(bcett_entry.data)
            self.dctx_bcett = _ThreadLocalDecompressor(bcett_bytes)
            self.cctx_bcett = _ThreadLocalCompressor(level=10, dict_bytes=bcett_bytes)

        self.by_dict_id: Dict[int, Tuple[_ThreadLocalDecompressor, _ThreadLocalCompressor]] = {}
        self.codecs: List[Tuple[_ThreadLocalDecompressor, _ThreadLocalCompressor]] = [
            (self.dctx_raw, self.cctx_raw),
            (self.dctx_zs, self.cctx_zs),
            (self.dctx_pack, self.cctx_pack),
        ]
        if self.dctx_bcett is not None and self.cctx_bcett is not None:
            self.codecs.append((self.dctx_bcett, self.cctx_bcett))

        named_pairs = {
            "zs.zsdic": (zs_bytes, self.dctx_zs, self.cctx_zs),
            "pack.zsdic": (pack_bytes, self.dctx_pack, self.cctx_pack),
        }
        if bcett_entry is not None and self.dctx_bcett is not None and self.cctx_bcett is not None:
            named_pairs["bcett.byml.zsdic"] = (bytes(bcett_entry.data), self.dctx_bcett, self.cctx_bcett)
        for entry in dic_sarc.get_files():
            if entry.name in named_pairs:
                ebytes, dec, comp = named_pairs[entry.name]
            else:
                ebytes = bytes(entry.data)
                dec = _ThreadLocalDecompressor(ebytes)
                comp = _ThreadLocalCompressor(level=10, dict_bytes=ebytes)
                self.codecs.append((dec, comp))
            try:
                did = zstd.ZstdCompressionDict(ebytes).dict_id()
                if did:
                    self.by_dict_id[did] = (dec, comp)
            except zstd.ZstdError:
                pass

    @staticmethod
    def _try_decompress_pair(
        raw: bytes,
        dec: _ThreadLocalDecompressor,
        comp: _ThreadLocalCompressor,
    ) -> Optional[Tuple[bytes, zstd.ZstdCompressor]]:
        try:
            return dec.decompress(raw), comp._instance()
        except zstd.ZstdError:
            try:
                with dec.stream_reader(io.BytesIO(raw)) as reader:
                    return reader.read(), comp._instance()
            except zstd.ZstdError:
                return None

    def decompress_bytes(self, raw: bytes) -> Tuple[bytes, zstd.ZstdCompressor]:
        """Decompress a Zstd buffer via O(1) frame ``dict_id`` lookup with multi-dictionary fallback."""
        try:
            ident = zstd.get_frame_parameters(raw).dict_id
        except zstd.ZstdError:
            ident = 0

        if ident and ident in self.by_dict_id:
            dec, comp = self.by_dict_id[ident]
            res = self._try_decompress_pair(raw, dec, comp)
            if res is not None:
                return res
        elif ident == 0:
            res = self._try_decompress_pair(raw, self.dctx_raw, self.cctx_raw)
            if res is not None:
                return res

        for dec, comp in self.codecs:
            res = self._try_decompress_pair(raw, dec, comp)
            if res is not None:
                return res
        raise RuntimeError("Could not decompress Zstd buffer with raw or ZsDic dictionaries")

    def compressor_for(self, path: str) -> zstd.ZstdCompressor:
        """Return an unwrapped ``zstd.ZstdCompressor`` matching ``path``'s dictionary convention."""
        low = path.replace("\\", "/").lower()
        if low.endswith(".pack.zs"):
            return self.cctx_pack._instance()
        if low.endswith(".bcett.byml.zs") and self.cctx_bcett is not None:
            return self.cctx_bcett._instance()
        if low.endswith(".zs") and not low.endswith(".rsizetable.zs"):
            return self.cctx_zs._instance()
        return self.cctx_raw._instance()

    def detect_zstd(self, path: str) -> Tuple[bytes, zstd.ZstdCompressor]:
        """Read and decompress a ``.zs`` file, returning ``(plain_bytes, matching_compressor)``."""
        with open(path, "rb") as f:
            raw = f.read()
        try:
            return self.decompress_bytes(raw)
        except RuntimeError as exc:
            raise RuntimeError(f"Could not decompress {path}") from exc


def read_maybe_zstd(path: str, codecs: CodecBundle) -> Tuple[bytes, Optional[zstd.ZstdCompressor]]:
    """Read a file that may be Zstd-compressed (``.zs``) or plain binary."""
    if path.lower().endswith(".zs"):
        return codecs.detect_zstd(path)
    with open(path, "rb") as f:
        return f.read(), None


def write_maybe_zstd(
    path: str,
    raw: bytes,
    cctx: Optional[zstd.ZstdCompressor],
    codecs: CodecBundle,
) -> None:
    """Write ``raw`` to ``path``, compressing with Zstd whenever ``path`` ends in ``.zs``."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as f_out:
        if path.lower().endswith(".zs"):
            compressor = cctx or codecs.cctx_raw
            f_out.write(compressor.compress(raw))
        else:
            f_out.write(raw)


def patch_npc_cloth(pack_path: str, codecs: CodecBundle) -> bool:
    """Strip Havok cloth simulation entries from a swapped NPC actor pack to prevent skeleton crashes."""
    if not os.path.exists(pack_path):
        return False
    raw_sarc, cctx = read_maybe_zstd(pack_path, codecs)
    m_sarc = oead.Sarc(raw_sarc)
    writer = oead.SarcWriter.from_sarc(m_sarc)
    if hasattr(writer, "set_min_alignment"):
        writer.set_min_alignment(8)
    modified = False

    for key in list(writer.files.keys()):
        if key.startswith("Phive/ControllerSetParam/") and key.endswith(".bgyml"):
            csp_raw = bytes(writer.files[key])
            ver = int.from_bytes(csp_raw[2:4], "little")
            csp_doc = byml.Byml(csp_raw).parse()
            csp_changed = False
            # Note: "ClothAdvandecOption" is Nintendo's literal spelling inside the BGYML schema.
            for cloth_key in ("Cloth", "ClothAdvandecOption", "ClothList", "ClothReaction"):
                if cloth_key in csp_doc and len(csp_doc[cloth_key]) > 0:
                    csp_doc[cloth_key] = []
                    csp_changed = True
            if csp_changed:
                writer.files[key] = byml.Writer(csp_doc, be=False, version=ver).get_bytes()
                modified = True

    for internal_path in list(writer.files.keys()):
        if internal_path.startswith(("Phive/ClothParam/", "Phive/ClothReaction/")):
            del writer.files[internal_path]
            modified = True

    if modified:
        _, sarc_bytes = writer.write()
        write_maybe_zstd(pack_path, bytes(sarc_bytes), cctx, codecs)
    return modified


def _merge_dict_three_way(base_d: dict, dst_d: dict, src_d: dict) -> dict:
    """Recursively 3-way merge nested BYML/BGYML dicts relative to ``base_d``."""
    merged = dict(dst_d)
    for k, src_v in src_d.items():
        in_base = k in base_d
        base_v = base_d.get(k)
        if in_base and base_v == src_v:
            continue
        dst_v = merged.get(k)
        if (
            in_base
            and isinstance(base_v, dict)
            and isinstance(dst_v, dict)
            and isinstance(src_v, dict)
        ):
            merged[k] = _merge_dict_three_way(base_v, dst_v, src_v)
        else:
            merged[k] = src_v
    for k in list(merged.keys()):
        if k in base_d and k not in src_d and merged[k] == base_d[k]:
            del merged[k]
    return merged


def _byml_dicts_conflict(base_d: dict, dicts: List[dict]) -> bool:
    """Return True if 2+ dicts modify the same leaf key in ``base_d`` to different values."""
    all_keys = set()
    for d in dicts:
        all_keys.update(d.keys())
    for k in all_keys:
        in_base = k in base_d
        base_v = base_d.get(k)
        changed = []
        for d in dicts:
            if k not in d:
                if in_base:
                    changed.append(("__DEL__", None))
            elif not in_base or d[k] != base_v:
                changed.append(("__SET__", d[k]))
        if len(changed) < 2:
            continue
        if (
            in_base
            and isinstance(base_v, dict)
            and all(kind == "__SET__" and isinstance(val, dict) for kind, val in changed)
        ):
            if _byml_dicts_conflict(base_v, [val for _, val in changed]):
                return True
            continue
        first_kind, first_val = changed[0]
        if any(kind != first_kind or val != first_val for kind, val in changed[1:]):
            return True
    return False


def _merge_bgyml_three_way(base_raw: bytes, dst_raw: bytes, src_raw: bytes) -> bytes:
    """Recursively 3-way merge a BGYML dict when multiple layers edit the same entry."""
    try:
        ver = int.from_bytes(dst_raw[2:4], "little")
        base_doc = byml.Byml(base_raw).parse()
        dst_doc = byml.Byml(dst_raw).parse()
        src_doc = byml.Byml(src_raw).parse()
    except Exception:
        return src_raw
    if not (isinstance(base_doc, dict) and isinstance(dst_doc, dict) and isinstance(src_doc, dict)):
        return src_raw
    merged = _merge_dict_three_way(base_doc, dst_doc, src_doc)
    return bytes(byml.Writer(merged, be=False, version=ver).get_bytes())


def analyze_actor_pack_compatibility(
    base_raw: bytes,
    layer_blobs: List[Tuple[str, bytes]],
) -> Tuple[bool, List[str], List[str]]:
    """Check whether overlapping ``Pack/Actor/*.pack*`` SARC layers can 3-way merge without subfile conflicts."""
    s_base = oead.Sarc(base_raw)
    base_map = {f.name: bytes(f.data) for f in s_base.get_files()}

    touched_by_entry: Dict[str, List[Tuple[str, bytes]]] = {}
    for owner_name, blob in layer_blobs:
        s_layer = oead.Sarc(blob)
        for entry in s_layer.get_files():
            data = bytes(entry.data)
            if data != base_map.get(entry.name):
                touched_by_entry.setdefault(entry.name, []).append((owner_name, data))

    conflicts: List[str] = []
    used_bgyml_merge = False
    used_msbt_merge = False
    for entry_name, edits in sorted(touched_by_entry.items()):
        if len(edits) < 2:
            continue
        first_bytes = edits[0][1]
        if all(b == first_bytes for _, b in edits[1:]):
            continue
        base_entry = base_map.get(entry_name)
        low_entry = entry_name.lower()
        if base_entry is not None and low_entry.endswith((".bgyml", ".byml")):
            try:
                base_doc = byml.Byml(base_entry).parse()
                edit_docs = [byml.Byml(b).parse() for _, b in edits]
                if isinstance(base_doc, dict) and all(isinstance(d, dict) for d in edit_docs):
                    if not _byml_dicts_conflict(base_doc, edit_docs):
                        used_bgyml_merge = True
                        continue
            except Exception:
                pass
        elif base_entry is not None and low_entry.endswith(".msbt"):
            try:
                msbt.load(base_entry)
                for _, b in edits:
                    msbt.load(b)
                used_msbt_merge = True
                continue
            except Exception:
                pass
        conflicts.append(entry_name)

    if conflicts:
        return False, [], conflicts
    sub_tags = ["3-way SARC"]
    if used_bgyml_merge:
        sub_tags.append("BGYML")
    if used_msbt_merge:
        sub_tags.append("MSBT")
    reason = f"Actor pack ({' + '.join(sub_tags)})"
    return True, [reason], []


def merge_actor_pack_layers(
    base_p: str,
    layer_paths: List[str],
    rando_p: Optional[str],
    out_p: str,
    codecs: CodecBundle,
) -> Tuple[int, int]:
    """3-way merge Pack/Actor SARC archives across character, visual mods, and randomizer."""
    base_raw, base_cctx = read_maybe_zstd(base_p, codecs)
    s_base = oead.Sarc(base_raw)
    base_map = {f.name: bytes(f.data) for f in s_base.get_files()}

    first_raw, first_cctx = read_maybe_zstd(layer_paths[0], codecs)
    writer = oead.SarcWriter.from_sarc(oead.Sarc(first_raw))
    if hasattr(writer, "set_min_alignment"):
        writer.set_min_alignment(8)

    def _apply_layer(layer_path: str) -> int:
        raw, _ = read_maybe_zstd(layer_path, codecs)
        applied = 0
        for entry in oead.Sarc(raw).get_files():
            data = bytes(entry.data)
            base_data = base_map.get(entry.name)
            if data == base_data:
                continue
            existing = bytes(writer.files[entry.name]) if entry.name in writer.files else None
            low_entry = entry.name.lower()
            if (
                base_data is not None
                and existing is not None
                and existing != base_data
                and low_entry.endswith((".bgyml", ".byml"))
            ):
                writer.files[entry.name] = _merge_bgyml_three_way(base_data, existing, data)
            elif base_data is not None and low_entry.endswith(".msbt"):
                # Always merge dialogue label-by-label onto vanilla so one mod never wipes another's text.
                try:
                    prior = [existing] if (existing is not None and existing != base_data) else []
                    merged_msbt, _ = msbt.merge_msbt_layers(base_data, prior + [data])
                    writer.files[entry.name] = merged_msbt
                except Exception:
                    writer.files[entry.name] = data
            else:
                writer.files[entry.name] = data
            applied += 1
        return applied

    applied_count = 0
    for extra_p in layer_paths[1:]:
        applied_count += _apply_layer(extra_p)
    if rando_p and os.path.exists(rando_p):
        applied_count += _apply_layer(rando_p)

    _, merged_bytes = writer.write()
    merged_raw = bytes(merged_bytes)
    os.makedirs(os.path.dirname(out_p), exist_ok=True)
    write_maybe_zstd(out_p, merged_raw, base_cctx or first_cctx or codecs.cctx_pack, codecs)
    return len(merged_raw), applied_count


def splice_non_overlapping_diffs(base_b: bytes, ui_b: bytes, rando_b: bytes) -> Tuple[bytes, int]:
    """Splice byte spans changed in ``ui_b`` onto ``rando_b`` where surrounding 8-byte context still matches ``base_b``."""
    out = bytearray(rando_b)
    if len(base_b) != len(ui_b):
        return bytes(out), 0
    diffs = [i for i in range(len(base_b)) if base_b[i] != ui_b[i]]
    spans: List[List[int]] = []
    for idx in diffs:
        if spans and idx == spans[-1][1]:
            spans[-1][1] = idx + 1
        else:
            spans.append([idx, idx + 1])
    applied = 0
    for a, b in spans:
        pre = max(0, a - 8)
        if (
            b + 8 <= len(out)
            and out[a:b] == base_b[a:b]
            and out[pre:a] == base_b[pre:a]
            and out[b : b + 8] == base_b[b : b + 8]
        ):
            out[a:b] = ui_b[a:b]
            applied += b - a
    return bytes(out), applied


def merge_blarc(base_p: str, ui_p: str, rando_p: str, out_p: str, codecs: CodecBundle) -> Tuple[int, int, int]:
    """3-way merge a single UI ``.blarc``/``.blarc.zs`` layout archive with randomizer edits."""
    base_raw, cctx = read_maybe_zstd(base_p, codecs)
    ui_raw, _ = read_maybe_zstd(ui_p, codecs)
    rando_raw, _ = read_maybe_zstd(rando_p, codecs)

    base_map = {f.name: bytes(f.data) for f in oead.Sarc(base_raw).get_files()}
    ui_sarc = oead.Sarc(ui_raw)
    ui_map = {f.name: bytes(f.data) for f in ui_sarc.get_files()}
    writer = oead.SarcWriter.from_sarc(ui_sarc)
    if hasattr(writer, "set_min_alignment"):
        writer.set_min_alignment(8)
    spliced_bytes = 0

    for f in oead.Sarc(rando_raw).get_files():
        r_data = bytes(f.data)
        b_data = base_map.get(f.name)
        if r_data == b_data:
            continue
        u_data = ui_map.get(f.name)
        if b_data is not None and u_data is not None and u_data != b_data:
            merged_sub, applied = splice_non_overlapping_diffs(b_data, u_data, r_data)
            writer.files[f.name] = merged_sub
            spliced_bytes += applied
        else:
            writer.files[f.name] = r_data

    _, out_sarc = writer.write()
    out_bytes = bytes(out_sarc)
    write_maybe_zstd(out_p, out_bytes, cctx, codecs)
    return len(out_bytes), max(len(ui_raw), len(rando_raw)), spliced_bytes


def parse_bntx(data: bytes) -> Dict[str, Tuple[int, int, bytes]]:
    """Parse a Nintendo Switch BNTX binary container into ``{tex_name: (data_offset, size, brti_header)}``."""
    if len(data) < 0x30 or data[:4] != b"BNTX":
        raise ValueError("Not a valid BNTX texture archive")
    cnt, ptrs_off = struct.unpack_from("<IQ", data, 0x24)
    if ptrs_off + cnt * 8 > len(data):
        raise ValueError(f"BNTX texture pointer table out of bounds (count={cnt}, off=0x{ptrs_off:x})")

    out: Dict[str, Tuple[int, int, bytes]] = {}
    for i in range(cnt):
        p = struct.unpack_from("<Q", data, ptrs_off + i * 8)[0]
        if p + 0x78 > len(data):
            raise ValueError(f"BNTX BRTI entry {i} out of bounds at 0x{p:x}")
        sz = struct.unpack_from("<I", data, p + 0x50)[0]
        noff = struct.unpack_from("<Q", data, p + 0x60)[0]
        poff = struct.unpack_from("<Q", data, p + 0x70)[0]
        if noff + 2 > len(data) or poff + 8 > len(data):
            raise ValueError(f"BNTX metadata pointers out of bounds for entry {i}")
        nlen = struct.unpack_from("<H", data, noff)[0]
        if noff + 2 + nlen > len(data):
            raise ValueError(f"BNTX texture name out of bounds for entry {i}")
        name = data[noff + 2 : noff + 2 + nlen].decode("utf-8", "replace")
        doff = struct.unpack_from("<Q", data, poff)[0]
        if doff + sz > len(data):
            raise ValueError(f"BNTX pixel data out of bounds for texture {name!r}")
        out[name] = (doff, sz, data[p : p + 0x54])
    return out


def merge_bntx(
    base_p: str,
    ui_p: str,
    rando_p: str,
    out_p: str,
    codecs: CodecBundle,
    prefer_rando_logo: bool = False,
) -> Tuple[int, List[str]]:
    """3-way merge a single UI ``.bntx``/``.bntx.zs`` texture archive with randomizer textures."""
    base_raw, cctx = read_maybe_zstd(base_p, codecs)
    ui_raw, _ = read_maybe_zstd(ui_p, codecs)
    rando_raw, _ = read_maybe_zstd(rando_p, codecs)

    b_tex, u_tex, r_tex = parse_bntx(base_raw), parse_bntx(ui_raw), parse_bntx(rando_raw)
    out = bytearray(ui_raw)
    patched: List[str] = []

    for name, (r_off, r_sz, r_hdr) in r_tex.items():
        r_px = rando_raw[r_off : r_off + r_sz]
        b_info = b_tex.get(name)
        if b_info and base_raw[b_info[0] : b_info[0] + b_info[1]] == r_px:
            continue
        u_info = u_tex.get(name)
        if not u_info or u_info[1] != r_sz or u_info[2] != r_hdr:
            continue
        u_px = ui_raw[u_info[0] : u_info[0] + u_info[1]]
        ui_changed = not (b_info and base_raw[b_info[0] : b_info[0] + b_info[1]] == u_px)
        if not ui_changed or prefer_rando_logo:
            out[u_info[0] : u_info[0] + r_sz] = r_px
            patched.append(name)

    out_bytes = bytes(out)
    write_maybe_zstd(out_p, out_bytes, cctx, codecs)
    return len(out_bytes), patched


def ensure_mod_restbl_headroom(mod_romfs: str, van_romfs: str, t_dst, codecs: CodecBundle) -> int:
    """Ensure every loose asset and SARC subfile in ``mod_romfs`` has safe RESTBL allocation in ``t_dst``."""
    bumped = 0
    if not mod_romfs or not os.path.isdir(mod_romfs):
        return 0
    pool_exts = (".bgyml", ".byml", ".baev", ".bphcl", ".asb", ".ainb", ".belnk", ".bslnk")
    for root, _, files in os.walk(mod_romfs):
        for filename in files:
            full_p = os.path.join(root, filename)
            rel_norm = os.path.relpath(full_p, mod_romfs).replace("\\", "/")
            low_norm = rel_norm.lower()
            if "resourcesizetable" in low_norm or rel_norm.startswith("Mals/") or low_norm.endswith(".bwav"):
                continue
            canon = rel_norm[:-3] if low_norm.endswith(".zs") else rel_norm
            canon_low = canon.lower()
            try:
                raw_b, _ = read_maybe_zstd(full_p, codecs)
            except Exception:
                continue
            if canon_low.endswith(".bfres"):
                van_p = os.path.join(van_romfs, *rel_norm.split("/")) if van_romfs else ""
                van_sz = 0
                if van_p and os.path.isfile(van_p):
                    try:
                        van_sz = len(read_maybe_zstd(van_p, codecs)[0])
                    except Exception:
                        van_sz = 0
                if van_sz == 0 or len(raw_b) > van_sz or t_dst.get_size(canon) is None:
                    cur = t_dst.get_size(canon) or 0
                    needed = len(raw_b) + 20 * 1024 * 1024
                    if needed > cur:
                        t_dst.set_size(canon, needed)
                        bumped += 1
                continue

            cur_top = t_dst.get_size(canon)
            if cur_top is None:
                needed_top = (len(raw_b) * 8 + 65536) if canon_low.endswith(pool_exts) else (len(raw_b) + 16384)
                t_dst.set_size(canon, needed_top)
                bumped += 1
            else:
                needed_top = len(raw_b) + 16384
                if needed_top > cur_top:
                    t_dst.set_size(canon, needed_top)
                    bumped += 1

            if low_norm.endswith((".pack.zs", ".sarc.zs", ".blarc.zs", ".pack", ".sarc", ".blarc")):
                try:
                    sarc_obj = oead.Sarc(raw_b)
                except Exception:
                    continue
                for sub in sarc_obj.get_files():
                    sub_name = sub.name[:-3] if sub.name.lower().endswith(".zs") else sub.name
                    sub_low = sub_name.lower()
                    if sub_low.endswith(".bwav"):
                        continue
                    sub_data = bytes(sub.data)
                    if sub.name.lower().endswith(".zs"):
                        try:
                            sub_data, _ = codecs.decompress_bytes(sub_data)
                        except Exception:
                            pass
                    cur_sub = t_dst.get_size(sub_name)
                    if sub_low.endswith(".bfres"):
                        needed_sub = len(sub_data) + 20 * 1024 * 1024
                        if cur_sub is None or needed_sub > cur_sub:
                            t_dst.set_size(sub_name, needed_sub)
                            bumped += 1
                    elif cur_sub is None:
                        needed_sub = (len(sub_data) * 8 + 65536) if sub_low.endswith(pool_exts) else (len(sub_data) + 8192)
                        t_dst.set_size(sub_name, needed_sub)
                        bumped += 1
                    else:
                        needed_sub = len(sub_data) + 8192
                        if needed_sub > cur_sub:
                            t_dst.set_size(sub_name, needed_sub)
                            bumped += 1
    return bumped


def merge_mals_layers(
    base_p: Optional[str],
    layer_entries: Sequence[Tuple[str, Optional[str]]],
    out_p: str,
    codecs: CodecBundle,
    *,
    synthesize_shop_captions: bool = False,
    actor_aliases: Optional[Mapping[str, str]] = None,
    conflicts: Optional[List[str]] = None,
) -> Tuple[int, int, int]:
    """N-way label-level merge of ``Mals/*.sarc*`` archives with 8-byte SARC alignment.

    Each element of ``layer_entries`` is ``(layer_sarc_path, layer_own_base_sarc_path)``.
    Dialogue labels both layers rewrote in the same words (higher-priority layer kept for those words)
    are appended to ``conflicts`` as ``"<msbt>:<label>"`` strings when a list is given.
    Returns ``(uncompressed_sarc_size, multi_layer_msbt_count, synthesized_shop_caption_count)``.
    """
    valid_layers = [(lp, bp) for lp, bp in layer_entries if lp and os.path.isfile(lp)]
    if not valid_layers:
        raise ValueError("merge_mals_layers called without any existing layer archives")

    sarc_map_cache: Dict[str, Tuple[bytes, Optional[zstd.ZstdCompressor], Dict[str, bytes]]] = {}

    def _load_sarc_map(path: str) -> Tuple[bytes, Optional[zstd.ZstdCompressor], Dict[str, bytes]]:
        norm = os.path.abspath(path)
        cached = sarc_map_cache.get(norm)
        if cached is None:
            raw, comp = read_maybe_zstd(norm, codecs)
            fmap = {f.name: bytes(f.data) for f in oead.Sarc(raw).get_files()}
            cached = (raw, comp, fmap)
            sarc_map_cache[norm] = cached
        return cached

    base_cctx: Optional[zstd.ZstdCompressor] = None
    target_base_map: Optional[Dict[str, bytes]] = None
    if base_p and os.path.isfile(base_p):
        _, base_cctx, target_base_map = _load_sarc_map(base_p)

    loaded_layers: List[Tuple[Dict[str, bytes], Optional[Dict[str, bytes]], Optional[zstd.ZstdCompressor]]] = []
    for lp, own_bp in valid_layers:
        _, l_cctx, l_map = _load_sarc_map(lp)
        own_b_map: Optional[Dict[str, bytes]]
        if own_bp and os.path.isfile(own_bp):
            _, _, own_b_map = _load_sarc_map(own_bp)
        else:
            own_b_map = target_base_map
        loaded_layers.append((l_map, own_b_map, l_cctx))

    all_names: set[str] = set(target_base_map.keys()) if target_base_map is not None else set()
    for l_map, _, _ in loaded_layers:
        all_names.update(l_map.keys())

    merged_files: Dict[str, bytes] = {}
    multi_merged_msbts = 0

    if target_base_map is not None:
        for entry_name in sorted(all_names):
            t_base_bytes = target_base_map.get(entry_name)
            edits: List[Tuple[bytes, Optional[bytes]]] = []
            for l_map, own_b_map, _ in loaded_layers:
                if entry_name not in l_map:
                    continue
                l_bytes = l_map[entry_name]
                ref_base_bytes = own_b_map.get(entry_name) if own_b_map is not None else t_base_bytes
                if l_bytes != ref_base_bytes:
                    edits.append((l_bytes, ref_base_bytes))

            if not edits:
                if t_base_bytes is not None:
                    merged_files[entry_name] = t_base_bytes
                continue

            if len(edits) == 1 and edits[0][1] == t_base_bytes and not entry_name.lower().endswith(".msbt"):
                merged_files[entry_name] = edits[0][0]
                continue

            if entry_name.lower().endswith(".msbt"):
                label_conflicts: List[Tuple[str, int, int]] = []
                try:
                    merged_msbt, _ = msbt.merge_msbt_layers_with_bases(t_base_bytes, edits, conflicts=label_conflicts)
                    merged_files[entry_name] = merged_msbt
                    if len(edits) >= 2:
                        multi_merged_msbts += 1
                    if conflicts is not None:
                        conflicts.extend(f"{entry_name}:{lbl}" for lbl, _, _ in label_conflicts)
                    continue
                except Exception:
                    if conflicts is not None:
                        conflicts.append(f"{entry_name}:<whole file, unreadable dialogue>")
            merged_files[entry_name] = edits[-1][0]
    else:
        merged_files.update(loaded_layers[0][0])
        for l_map, _, _ in loaded_layers[1:]:
            for entry_name, l_bytes in l_map.items():
                cur_bytes = merged_files.get(entry_name)
                if cur_bytes is None:
                    merged_files[entry_name] = l_bytes
                elif cur_bytes != l_bytes:
                    if entry_name.lower().endswith(".msbt"):
                        try:
                            merged_msbt, _ = msbt.merge_msbt_layers(None, [cur_bytes, l_bytes])
                            merged_files[entry_name] = merged_msbt
                            multi_merged_msbts += 1
                            continue
                        except Exception:
                            pass
                    merged_files[entry_name] = l_bytes

    shop_captions_added = 0
    if synthesize_shop_captions and "ActorMsg/PouchContent.msbt" in merged_files:
        try:
            patched_pouch, shop_captions_added = msbt.ensure_pouch_shop_captions(
                merged_files["ActorMsg/PouchContent.msbt"],
                actor_aliases=actor_aliases,
            )
            if shop_captions_added:
                merged_files["ActorMsg/PouchContent.msbt"] = patched_pouch
        except Exception:
            shop_captions_added = 0

    mal_bytes = byml_codec.build_sarc(merged_files, alignment=8)
    first_cctx = next((c for _, _, c in loaded_layers if c is not None), None)
    os.makedirs(os.path.dirname(out_p), exist_ok=True)
    write_maybe_zstd(out_p, mal_bytes, base_cctx or first_cctx or codecs.cctx_zs, codecs)
    return len(mal_bytes), multi_merged_msbts, shop_captions_added


# --- BARS Audio Archive Parsing & 3-Way Merging ---

@dataclass
class BarsEntry:
    """Single CRC-indexed audio entry pairing an AMTA metadata block with its optional audio asset."""

    crc: int
    amta: bytes
    asset: Optional[bytes]  # None when asset_off == 0xFFFFFFFF


@dataclass
class BarsArchive:
    """Parsed representation of a little-endian Nintendo BARS audio table."""

    version: int
    bom: int
    entries: Dict[int, BarsEntry]


def extract_amta_name(amta: bytes, crc: int) -> str:
    """Extract the trailing track name from an AMTA v4/v5 block, falling back to hex CRC."""
    m = re.search(rb"([A-Za-z][A-Za-z0-9_.\-]{2,})\x00+$", amta)
    if m:
        return m.group(1).decode("ascii", "replace")
    return f"track_{crc:08x}"


def parse_bars(data: bytes) -> BarsArchive:
    """Parse a little-endian BARS audio archive into CRC-indexed AMTA and asset slices."""
    if len(data) < 0x10 or data[:4] != b"BARS":
        raise ValueError("Not a valid BARS archive")
    _magic, _fsize, bom, ver, count = struct.unpack_from("<4sIHHI", data, 0)
    if bom != 0xFEFF:
        raise ValueError(f"Unsupported BARS byte order: 0x{bom:04x}")

    crc_off = 0x10
    tbl_off = crc_off + count * 4
    if tbl_off + count * 8 > len(data):
        raise ValueError(f"BARS offset table out of bounds (count={count})")

    crcs = struct.unpack_from(f"<{count}I", data, crc_off)
    pairs = [struct.unpack_from("<II", data, tbl_off + i * 8) for i in range(count)]

    valid_asset_offs = sorted({so for _, so in pairs if so != 0xFFFFFFFF})
    if valid_asset_offs and valid_asset_offs[-1] > len(data):
        raise ValueError(f"BARS asset offset 0x{valid_asset_offs[-1]:x} exceeds archive length {len(data)}")

    asset_bounds: Dict[int, int] = {}
    for idx, so in enumerate(valid_asset_offs):
        asset_bounds[so] = valid_asset_offs[idx + 1] if idx + 1 < len(valid_asset_offs) else len(data)

    entries: Dict[int, BarsEntry] = {}
    for crc, (amta_off, asset_off) in zip(crcs, pairs):
        if amta_off + 12 > len(data) or data[amta_off : amta_off + 4] != b"AMTA":
            raise ValueError(f"Invalid AMTA block at 0x{amta_off:x} for CRC 0x{crc:08x}")
        amta_sz = struct.unpack_from("<I", data, amta_off + 8)[0]
        if amta_sz < 12 or amta_off + amta_sz > len(data):
            raise ValueError(f"Truncated AMTA block (size={amta_sz}) at 0x{amta_off:x} for CRC 0x{crc:08x}")
        amta_bytes = data[amta_off : amta_off + amta_sz]
        asset_bytes = None if asset_off == 0xFFFFFFFF else data[asset_off : asset_bounds[asset_off]]
        entries[crc] = BarsEntry(crc=crc, amta=amta_bytes, asset=asset_bytes)

    return BarsArchive(version=ver, bom=bom, entries=entries)


def build_bars(archive: BarsArchive) -> bytes:
    """Rebuild a little-endian BARS archive with sorted CRCs, 4B AMTA alignment, and 64B asset alignment."""
    sorted_crcs = sorted(archive.entries.keys())
    count = len(sorted_crcs)
    header_size = 0x10 + count * 4 + count * 8

    out = bytearray(header_size)

    def _pad(align: int) -> None:
        rem = len(out) % align
        if rem:
            out.extend(b"\x00" * (align - rem))

    amta_offsets: List[int] = []
    for crc in sorted_crcs:
        _pad(4)
        amta_offsets.append(len(out))
        out.extend(archive.entries[crc].amta)

    asset_offset_cache: Dict[bytes, int] = {}
    asset_offsets: List[int] = []
    for crc in sorted_crcs:
        asset = archive.entries[crc].asset
        if asset is None:
            asset_offsets.append(0xFFFFFFFF)
        elif asset in asset_offset_cache:
            # Deduplicate identical audio blobs to keep rebuilt archives compact.
            asset_offsets.append(asset_offset_cache[asset])
        else:
            _pad(0x40)
            off = len(out)
            asset_offset_cache[asset] = off
            asset_offsets.append(off)
            out.extend(asset)

    struct.pack_into("<4sIHHI", out, 0, b"BARS", len(out), archive.bom, archive.version, count)
    crc_off = 0x10
    for idx, crc in enumerate(sorted_crcs):
        struct.pack_into("<I", out, crc_off + idx * 4, crc)
    tbl_off = crc_off + count * 4
    for idx, (ao, so) in enumerate(zip(amta_offsets, asset_offsets)):
        struct.pack_into("<II", out, tbl_off + idx * 8, ao, so)

    return bytes(out)


def read_bars_raw(path: str, codecs: CodecBundle) -> Tuple[bytes, Optional[zstd.ZstdCompressor]]:
    """Read a ``.bars`` or ``.bars.zs`` file, returning plain BARS bytes and optional compressor."""
    return read_maybe_zstd(path, codecs)


def bars_changed_entries(van_arc: BarsArchive, mod_arc: BarsArchive) -> Dict[int, str]:
    """Return ``{crc: track_name}`` for every entry modified or added in ``mod_arc`` vs. ``van_arc``."""
    changed: Dict[int, str] = {}
    for crc, ment in mod_arc.entries.items():
        vent = van_arc.entries.get(crc)
        if vent is None or ment.amta != vent.amta or ment.asset != vent.asset:
            changed[crc] = extract_amta_name(ment.amta, crc)
    return changed


def analyze_bars_compatibility(
    base_raw: bytes,
    mod_blobs: List[Tuple[str, bytes]],
) -> Tuple[bool, List[str], List[str]]:
    """Compare 2+ BARS blobs against vanilla ``base_raw``.

    Returns ``(is_cleanly_mergeable, merged_track_labels, conflicting_track_labels)``.
    """
    van_arc = parse_bars(base_raw)
    crc_owners: Dict[int, List[str]] = {}
    crc_names: Dict[int, str] = {}
    crc_payloads: Dict[int, List[Tuple[bytes, Optional[bytes]]]] = {}

    for mod_name, raw in mod_blobs:
        mod_arc = parse_bars(raw)
        changed = bars_changed_entries(van_arc, mod_arc)
        for crc, tname in changed.items():
            ent = mod_arc.entries[crc]
            crc_owners.setdefault(crc, []).append(mod_name)
            crc_names[crc] = tname
            crc_payloads.setdefault(crc, []).append((ent.amta, ent.asset))

    merged_labels: List[str] = []
    conflict_labels: List[str] = []
    for crc, owners in crc_owners.items():
        tname = crc_names[crc]
        if len(owners) > 1:
            # Identical edits by two mods do not actually conflict.
            unique_payloads = set(crc_payloads[crc])
            if len(unique_payloads) > 1:
                conflict_labels.append(f"{tname} ({' vs '.join(owners)})")
                continue
        merged_labels.append(f"{tname} ({owners[-1]})")

    return (len(conflict_labels) == 0), merged_labels, conflict_labels


def merge_bars_files(
    base_p: str,
    mod_sources: List[Tuple[str, str]],
    out_p: str,
    codecs: CodecBundle,
) -> Tuple[int, int, List[str], List[str]]:
    """3-way merge multiple mods' BARS files against vanilla ``base_p``.

    Returns ``(merged_size, vanilla_size, applied_tracks, overwritten_conflicts)``.
    """
    base_raw, cctx = read_bars_raw(base_p, codecs)
    van_arc = parse_bars(base_raw)
    merged_entries: Dict[int, BarsEntry] = dict(van_arc.entries)

    touched_by: Dict[int, Tuple[str, BarsEntry]] = {}
    applied_tracks: List[str] = []
    conflicts: List[str] = []

    for mod_name, mod_p in mod_sources:
        mod_raw, _ = read_bars_raw(mod_p, codecs)
        mod_arc = parse_bars(mod_raw)
        changed = bars_changed_entries(van_arc, mod_arc)
        for crc, tname in changed.items():
            ent = mod_arc.entries[crc]
            if crc in touched_by:
                prev_mod, prev_ent = touched_by[crc]
                if prev_ent.amta != ent.amta or prev_ent.asset != ent.asset:
                    conflicts.append(f"{tname}: {mod_name} overwrote {prev_mod}")
            touched_by[crc] = (mod_name, ent)
            merged_entries[crc] = ent
            applied_tracks.append(f"{tname} [{mod_name}]")

    merged_raw = build_bars(BarsArchive(version=van_arc.version, bom=van_arc.bom, entries=merged_entries))
    write_maybe_zstd(out_p, merged_raw, cctx, codecs)

    return len(merged_raw), len(base_raw), applied_tracks, conflicts


def ensure_mod_restbl_headroom(mod_romfs: str, van_romfs: str, t_dst, codecs: CodecBundle) -> int:
    """Ensure every loose asset and SARC subfile in ``mod_romfs`` has safe RESTBL allocation in ``t_dst``."""
    bumped = 0
    if not mod_romfs or not os.path.isdir(mod_romfs):
        return 0
    pool_exts = (".bgyml", ".byml", ".baev", ".bphcl", ".asb", ".ainb", ".belnk", ".bslnk")
    for root, _, files in os.walk(mod_romfs):
        for filename in files:
            full_p = os.path.join(root, filename)
            rel_norm = os.path.relpath(full_p, mod_romfs).replace("\\", "/")
            low_norm = rel_norm.lower()
            if "resourcesizetable" in low_norm or rel_norm.startswith("Mals/") or low_norm.endswith(".bwav"):
                continue
            canon = rel_norm[:-3] if low_norm.endswith(".zs") else rel_norm
            canon_low = canon.lower()
            try:
                raw_b, _ = read_maybe_zstd(full_p, codecs)
            except Exception:
                continue
            if canon_low.endswith(".bfres"):
                van_p = os.path.join(van_romfs, *rel_norm.split("/")) if van_romfs else ""
                van_sz = 0
                if van_p and os.path.isfile(van_p):
                    try:
                        van_sz = len(read_maybe_zstd(van_p, codecs)[0])
                    except Exception:
                        van_sz = 0
                if van_sz == 0 or len(raw_b) > van_sz or t_dst.get_size(canon) is None:
                    cur = t_dst.get_size(canon) or 0
                    needed = len(raw_b) + 20 * 1024 * 1024
                    if needed > cur:
                        t_dst.set_size(canon, needed)
                        bumped += 1
                continue

            cur_top = t_dst.get_size(canon)
            if cur_top is None:
                needed_top = (len(raw_b) * 8 + 65536) if canon_low.endswith(pool_exts) else (len(raw_b) + 16384)
                t_dst.set_size(canon, needed_top)
                bumped += 1
            else:
                needed_top = len(raw_b) + 16384
                if needed_top > cur_top:
                    t_dst.set_size(canon, needed_top)
                    bumped += 1

            if low_norm.endswith((".pack.zs", ".sarc.zs", ".blarc.zs", ".pack", ".sarc", ".blarc")):
                try:
                    sarc_obj = oead.Sarc(raw_b)
                except Exception:
                    continue
                for sub in sarc_obj.get_files():
                    sub_name = sub.name[:-3] if sub.name.lower().endswith(".zs") else sub.name
                    sub_low = sub_name.lower()
                    if sub_low.endswith(".bwav"):
                        continue
                    sub_data = bytes(sub.data)
                    if sub.name.lower().endswith(".zs"):
                        try:
                            sub_data, _ = codecs.decompress_bytes(sub_data)
                        except Exception:
                            pass
                    cur_sub = t_dst.get_size(sub_name)
                    if sub_low.endswith(".bfres"):
                        needed_sub = len(sub_data) + 20 * 1024 * 1024
                        if cur_sub is None or needed_sub > cur_sub:
                            t_dst.set_size(sub_name, needed_sub)
                            bumped += 1
                    elif cur_sub is None:
                        needed_sub = (len(sub_data) * 8 + 65536) if sub_low.endswith(pool_exts) else (len(sub_data) + 8192)
                        t_dst.set_size(sub_name, needed_sub)
                        bumped += 1
                    else:
                        needed_sub = len(sub_data) + 8192
                        if needed_sub > cur_sub:
                            t_dst.set_size(sub_name, needed_sub)
                            bumped += 1
    return bumped


def merge_restbl_from_mod(mod_romfs: str, t_src, t_dst, codecs: CodecBundle) -> int:
    """Copy higher RESTBL allocation entries from ``t_src`` into ``t_dst`` for every asset shipped in ``mod_romfs``."""
    count = 0
    for root, _, files in os.walk(mod_romfs):
        for filename in files:
            full_path = os.path.join(root, filename)
            # RESTBL canonical keys always use forward slashes even on Windows.
            rel_path = os.path.relpath(full_path, mod_romfs).replace("\\", "/")
            if "ResourceSizeTable" in rel_path or rel_path.startswith("Mals/"):
                continue

            canon_paths = [rel_path[:-3] if rel_path.endswith(".zs") else rel_path]
            low = rel_path.lower()
            if low.endswith((".pack.zs", ".sarc.zs", ".blarc.zs", ".pack", ".sarc", ".blarc")):
                sarc_data, _ = read_maybe_zstd(full_path, codecs)
                canon_paths.extend(
                    f.name[:-3] if f.name.endswith(".zs") else f.name
                    for f in oead.Sarc(sarc_data).get_files()
                )

            for cp in canon_paths:
                size = t_src.get_size(cp)
                if size is not None:
                    cur = t_dst.get_size(cp)
                    if cur is None or size > cur:
                        t_dst.set_size(cp, size)
                        count += 1
    return count


def merge_blarc_layers(
    base_p: str,
    ui_paths: List[str],
    rando_p: Optional[str],
    out_p: str,
    codecs: CodecBundle,
) -> Tuple[int, int, int]:
    """Stack 1+ UI ``.blarc``/``.blarc.zs`` mods in load order and splice Randomizer edits on top."""
    base_raw, cctx = read_maybe_zstd(base_p, codecs)
    base_map = {f.name: bytes(f.data) for f in oead.Sarc(base_raw).get_files()}

    all_layers = [p for p in ui_paths if p and os.path.isfile(p)]
    if rando_p and os.path.isfile(rando_p):
        all_layers.append(rando_p)
    if not all_layers:
        write_maybe_zstd(out_p, base_raw, cctx, codecs)
        return len(base_raw), len(base_raw), 0

    cur_raw, _ = read_maybe_zstd(all_layers[0], codecs)
    max_in = max(len(base_raw), len(cur_raw))
    spliced_bytes = 0

    for next_p in all_layers[1:]:
        next_raw, _ = read_maybe_zstd(next_p, codecs)
        max_in = max(max_in, len(next_raw))
        cur_sarc = oead.Sarc(cur_raw)
        cur_map = {f.name: bytes(f.data) for f in cur_sarc.get_files()}
        writer = oead.SarcWriter.from_sarc(cur_sarc)
        if hasattr(writer, "set_min_alignment"):
            writer.set_min_alignment(8)

        for f in oead.Sarc(next_raw).get_files():
            n_data = bytes(f.data)
            b_data = base_map.get(f.name)
            if n_data == b_data:
                continue
            c_data = cur_map.get(f.name)
            if b_data is not None and c_data is not None and c_data != b_data:
                merged_sub, applied = splice_non_overlapping_diffs(b_data, c_data, n_data)
                writer.files[f.name] = merged_sub
                spliced_bytes += applied
            else:
                writer.files[f.name] = n_data

        _, out_sarc = writer.write()
        cur_raw = bytes(out_sarc)

    write_maybe_zstd(out_p, cur_raw, cctx, codecs)
    return len(cur_raw), max_in, spliced_bytes


def merge_bntx_layers(
    base_p: str,
    ui_paths: List[str],
    rando_p: Optional[str],
    out_p: str,
    codecs: CodecBundle,
    prefer_rando_logo: bool = False,
) -> Tuple[int, List[str]]:
    """Stack 1+ UI ``.bntx``/``.bntx.zs`` texture archives in load order and apply Randomizer textures."""
    base_raw, cctx = read_maybe_zstd(base_p, codecs)
    b_tex = parse_bntx(base_raw)

    valid_ui = [p for p in ui_paths if p and os.path.isfile(p)]
    if not valid_ui:
        src_raw = read_maybe_zstd(rando_p, codecs)[0] if (rando_p and os.path.isfile(rando_p)) else base_raw
        write_maybe_zstd(out_p, src_raw, cctx, codecs)
        return len(src_raw), []

    first_raw, _ = read_maybe_zstd(valid_ui[0], codecs)
    out = bytearray(first_raw)
    out_tex = parse_bntx(first_raw)
    ui_modified: set[str] = set()

    for name, (o_off, o_sz, _hdr) in out_tex.items():
        b_info = b_tex.get(name)
        if not (b_info and base_raw[b_info[0] : b_info[0] + b_info[1]] == first_raw[o_off : o_off + o_sz]):
            ui_modified.add(name)

    for next_p in valid_ui[1:]:
        n_raw, _ = read_maybe_zstd(next_p, codecs)
        n_tex = parse_bntx(n_raw)
        for name, (n_off, n_sz, n_hdr) in n_tex.items():
            n_px = n_raw[n_off : n_off + n_sz]
            b_info = b_tex.get(name)
            if b_info and base_raw[b_info[0] : b_info[0] + b_info[1]] == n_px:
                continue
            o_info = out_tex.get(name)
            if o_info and o_info[1] == n_sz and o_info[2] == n_hdr:
                out[o_info[0] : o_info[0] + n_sz] = n_px
                ui_modified.add(name)

    patched: List[str] = []
    if rando_p and os.path.isfile(rando_p):
        r_raw, _ = read_maybe_zstd(rando_p, codecs)
        r_tex = parse_bntx(r_raw)
        for name, (r_off, r_sz, r_hdr) in r_tex.items():
            r_px = r_raw[r_off : r_off + r_sz]
            b_info = b_tex.get(name)
            if b_info and base_raw[b_info[0] : b_info[0] + b_info[1]] == r_px:
                continue
            o_info = out_tex.get(name)
            if not o_info or o_info[1] != r_sz or o_info[2] != r_hdr:
                continue
            if name not in ui_modified or prefer_rando_logo:
                out[o_info[0] : o_info[0] + r_sz] = r_px
                patched.append(name)

    out_bytes = bytes(out)
    write_maybe_zstd(out_p, out_bytes, cctx, codecs)
    return len(out_bytes), patched


def merge_mals_layers(
    base_p: Optional[str],
    layer_entries: Sequence[Tuple[str, Optional[str]]],
    out_p: str,
    codecs: CodecBundle,
    *,
    synthesize_shop_captions: bool = False,
    actor_aliases: Optional[Mapping[str, str]] = None,
    conflicts: Optional[List[str]] = None,
) -> Tuple[int, int, int]:
    """N-way label-level merge of ``Mals/*.sarc*`` archives with 8-byte SARC alignment.

    Each element of ``layer_entries`` is ``(layer_sarc_path, layer_own_base_sarc_path)``.
    Dialogue labels both layers rewrote in the same words (higher-priority layer kept for those words)
    are appended to ``conflicts`` as ``"<msbt>:<label>"`` strings when a list is given.
    Returns ``(uncompressed_sarc_size, multi_layer_msbt_count, synthesized_shop_caption_count)``.
    """
    valid_layers = [(lp, bp) for lp, bp in layer_entries if lp and os.path.isfile(lp)]
    if not valid_layers:
        raise ValueError("merge_mals_layers called without any existing layer archives")

    sarc_map_cache: Dict[str, Tuple[bytes, Optional[zstd.ZstdCompressor], Dict[str, bytes]]] = {}

    def _load_sarc_map(path: str) -> Tuple[bytes, Optional[zstd.ZstdCompressor], Dict[str, bytes]]:
        norm = os.path.abspath(path)
        cached = sarc_map_cache.get(norm)
        if cached is None:
            raw, comp = read_maybe_zstd(norm, codecs)
            fmap = {f.name: bytes(f.data) for f in oead.Sarc(raw).get_files()}
            cached = (raw, comp, fmap)
            sarc_map_cache[norm] = cached
        return cached

    base_cctx: Optional[zstd.ZstdCompressor] = None
    target_base_map: Optional[Dict[str, bytes]] = None
    if base_p and os.path.isfile(base_p):
        _, base_cctx, target_base_map = _load_sarc_map(base_p)

    loaded_layers: List[Tuple[Dict[str, bytes], Optional[Dict[str, bytes]], Optional[zstd.ZstdCompressor]]] = []
    for lp, own_bp in valid_layers:
        _, l_cctx, l_map = _load_sarc_map(lp)
        own_b_map: Optional[Dict[str, bytes]]
        if own_bp and os.path.isfile(own_bp):
            _, _, own_b_map = _load_sarc_map(own_bp)
        else:
            own_b_map = target_base_map
        loaded_layers.append((l_map, own_b_map, l_cctx))

    all_names: set[str] = set(target_base_map.keys()) if target_base_map is not None else set()
    for l_map, _, _ in loaded_layers:
        all_names.update(l_map.keys())

    merged_files: Dict[str, bytes] = {}
    multi_merged_msbts = 0

    if target_base_map is not None:
        for entry_name in sorted(all_names):
            t_base_bytes = target_base_map.get(entry_name)
            edits: List[Tuple[bytes, Optional[bytes]]] = []
            for l_map, own_b_map, _ in loaded_layers:
                if entry_name not in l_map:
                    continue
                l_bytes = l_map[entry_name]
                ref_base_bytes = own_b_map.get(entry_name) if own_b_map is not None else t_base_bytes
                if l_bytes != ref_base_bytes:
                    edits.append((l_bytes, ref_base_bytes))

            if not edits:
                if t_base_bytes is not None:
                    merged_files[entry_name] = t_base_bytes
                continue

            if len(edits) == 1 and edits[0][1] == t_base_bytes and not entry_name.lower().endswith(".msbt"):
                merged_files[entry_name] = edits[0][0]
                continue

            if entry_name.lower().endswith(".msbt"):
                label_conflicts: List[Tuple[str, int, int]] = []
                try:
                    merged_msbt, _ = msbt.merge_msbt_layers_with_bases(t_base_bytes, edits, conflicts=label_conflicts)
                    merged_files[entry_name] = merged_msbt
                    if len(edits) >= 2:
                        multi_merged_msbts += 1
                    if conflicts is not None:
                        conflicts.extend(f"{entry_name}:{lbl}" for lbl, _, _ in label_conflicts)
                    continue
                except Exception:
                    if conflicts is not None:
                        conflicts.append(f"{entry_name}:<whole file, unreadable dialogue>")
            merged_files[entry_name] = edits[-1][0]
    else:
        # Fallback when vanilla base archive is unavailable on disk: start from first layer
        # and merge subsequent layers' differing/added MSBT labels cleanly.
        merged_files.update(loaded_layers[0][0])
        for l_map, _, _ in loaded_layers[1:]:
            for entry_name, l_bytes in l_map.items():
                cur_bytes = merged_files.get(entry_name)
                if cur_bytes is None:
                    merged_files[entry_name] = l_bytes
                elif cur_bytes != l_bytes:
                    if entry_name.lower().endswith(".msbt"):
                        try:
                            merged_msbt, _ = msbt.merge_msbt_layers(None, [cur_bytes, l_bytes])
                            merged_files[entry_name] = merged_msbt
                            multi_merged_msbts += 1
                            continue
                        except Exception:
                            pass
                    merged_files[entry_name] = l_bytes

    shop_captions_added = 0
    if synthesize_shop_captions and "ActorMsg/PouchContent.msbt" in merged_files:
        try:
            patched_pouch, shop_captions_added = msbt.ensure_pouch_shop_captions(
                merged_files["ActorMsg/PouchContent.msbt"],
                actor_aliases=actor_aliases,
            )
            if shop_captions_added:
                merged_files["ActorMsg/PouchContent.msbt"] = patched_pouch
        except Exception:
            shop_captions_added = 0

    mal_bytes = byml_codec.build_sarc(merged_files, alignment=8)
    first_cctx = next((c for _, _, c in loaded_layers if c is not None), None)
    os.makedirs(os.path.dirname(out_p), exist_ok=True)
    write_maybe_zstd(out_p, mal_bytes, base_cctx or first_cctx or codecs.cctx_zs, codecs)
    return len(mal_bytes), multi_merged_msbts, shop_captions_added


def _is_rowid_rsdb_list(root: object) -> bool:
    """Return True when ``root`` is a standard RSDB list of dicts keyed by string ``__RowId``."""
    return isinstance(root, list) and all(
        isinstance(r, dict) and isinstance(r.get("__RowId"), str) for r in root
    )


def analyze_rsdb_compatibility(
    base_raw: bytes,
    layer_blobs: List[Tuple[str, bytes]],
) -> Tuple[bool, List[str], List[str]]:
    """Check whether overlapping ``RSDB/*.rstbl.byml(.zs)`` tables can 3-way merge cleanly by ``__RowId``."""
    try:
        base_doc = byml_codec.load(base_raw)
    except Exception:
        return False, [], ["Unsupported RSDB table layout"]
    base_root = base_doc.get("root")
    if not _is_rowid_rsdb_list(base_root):
        return False, [], ["Unsupported RSDB table layout"]

    base_by: Dict[str, dict] = {r["__RowId"]: r for r in base_root}
    touched_by_id: Dict[str, List[Tuple[str, Optional[dict]]]] = {}

    for owner_name, blob in layer_blobs:
        try:
            layer_doc = byml_codec.load(blob)
        except Exception:
            return False, [], ["Unsupported RSDB table layout"]
        layer_root = layer_doc.get("root")
        if not _is_rowid_rsdb_list(layer_root):
            return False, [], ["Unsupported RSDB table layout"]
        seen: set[str] = set()
        for row in layer_root:
            rid = row["__RowId"]
            seen.add(rid)
            b_row = base_by.get(rid)
            if b_row is None or row != b_row:
                touched_by_id.setdefault(rid, []).append((owner_name, row))
        for rid in base_by:
            if rid not in seen:
                touched_by_id.setdefault(rid, []).append((owner_name, None))

    conflicts: List[str] = []
    for rid, edits in sorted(touched_by_id.items()):
        if len(edits) < 2:
            continue
        if all(r == edits[0][1] for _, r in edits[1:]):
            continue
        if any(r is None for _, r in edits):
            conflicts.append(rid)
            continue
        b_row = base_by.get(rid, {})
        edit_dicts = [r for _, r in edits if r is not None]
        if _byml_dicts_conflict(b_row, edit_dicts):
            conflicts.append(rid)

    if conflicts:
        return False, [], conflicts
    return True, ["RSDB table (row-level 3-way BYML)"], []


def merge_rsdb_layers(
    base_p: Optional[str],
    layer_entries: Sequence[Tuple[str, Optional[str]]],
    out_p: str,
    codecs: CodecBundle,
) -> Tuple[int, int, int]:
    """Row-level 3-way merge of ``RSDB/*.rstbl.byml(.zs)`` tables preserving v7 BYML scalar types.

    Each element of ``layer_entries`` is ``(layer_rsdb_path, layer_own_base_rsdb_path)``.
    Returns ``(uncompressed_size, max_input_size, applied_row_delta_count)``.
    """
    valid_layers = [(lp, bp) for lp, bp in layer_entries if lp and os.path.isfile(lp)]
    if not valid_layers:
        raise ValueError("merge_rsdb_layers called without any existing RSDB layer files")

    doc_cache: Dict[str, Tuple[bytes, Optional[zstd.ZstdCompressor], Optional[dict]]] = {}

    def _load_rsdb(path: str) -> Tuple[bytes, Optional[zstd.ZstdCompressor], Optional[dict]]:
        norm = os.path.abspath(path)
        cached = doc_cache.get(norm)
        if cached is None:
            raw, comp = read_maybe_zstd(norm, codecs)
            try:
                doc = byml_codec.load(raw)
                if not _is_rowid_rsdb_list(doc.get("root")):
                    doc = None
            except Exception:
                doc = None
            cached = (raw, comp, doc)
            doc_cache[norm] = cached
        return cached

    base_cctx: Optional[zstd.ZstdCompressor] = None
    target_base_doc: Optional[dict] = None
    target_base_by: Optional[Dict[str, dict]] = None
    max_in = 0

    if base_p and os.path.isfile(base_p):
        b_raw, base_cctx, target_base_doc = _load_rsdb(base_p)
        max_in = max(max_in, len(b_raw))
        if target_base_doc is None:
            last_raw, last_cctx, _ = _load_rsdb(valid_layers[-1][0])
            max_in = max(max_in, len(last_raw))
            write_maybe_zstd(out_p, last_raw, base_cctx or last_cctx or codecs.cctx_zs, codecs)
            return len(last_raw), max_in, 0
        target_base_by = {r["__RowId"]: r for r in target_base_doc["root"]}

    first_cctx: Optional[zstd.ZstdCompressor] = None
    loaded_layers: List[Tuple[dict, Optional[Dict[str, dict]]]] = []
    for lp, own_bp in valid_layers:
        l_raw, l_cctx, l_doc = _load_rsdb(lp)
        max_in = max(max_in, len(l_raw))
        if first_cctx is None and l_cctx is not None:
            first_cctx = l_cctx
        if l_doc is None:
            last_raw, last_cctx, _ = _load_rsdb(valid_layers[-1][0])
            max_in = max(max_in, len(last_raw))
            write_maybe_zstd(out_p, last_raw, base_cctx or last_cctx or first_cctx or codecs.cctx_zs, codecs)
            return len(last_raw), max_in, 0
        ref_by = target_base_by
        if own_bp and os.path.isfile(own_bp) and (not base_p or os.path.abspath(own_bp) != os.path.abspath(base_p)):
            _, _, own_doc = _load_rsdb(own_bp)
            if own_doc is not None:
                ref_by = {r["__RowId"]: r for r in own_doc["root"]}
        loaded_layers.append((l_doc, ref_by))

    applied_rows = 0
    if target_base_doc is not None and target_base_by is not None:
        header_doc = target_base_doc
        merged_by: Dict[str, dict] = {r["__RowId"]: dict(r) for r in target_base_doc["root"]}
        layer_iter = loaded_layers
    else:
        header_doc = loaded_layers[0][0]
        merged_by = {r["__RowId"]: dict(r) for r in header_doc["root"]}
        layer_iter = loaded_layers[1:]

    for l_doc, ref_base_by in layer_iter:
        seen_in_layer: set[str] = set()
        for row in l_doc["root"]:
            rid = row["__RowId"]
            seen_in_layer.add(rid)
            ref_row = ref_base_by.get(rid) if ref_base_by is not None else None
            if ref_row is not None and row == ref_row:
                continue
            if rid not in merged_by or ref_row is None:
                if rid in merged_by:
                    if merged_by[rid] != row:
                        merged_by[rid] = {**merged_by[rid], **row}
                        applied_rows += 1
                else:
                    merged_by[rid] = dict(row)
                    applied_rows += 1
            else:
                merged_by[rid] = _merge_dict_three_way(ref_row, merged_by[rid], row)
                applied_rows += 1

        if ref_base_by is not None:
            for rid, ref_row in ref_base_by.items():
                if rid not in seen_in_layer and rid in merged_by:
                    t_row = target_base_by.get(rid) if target_base_by is not None else ref_row
                    if merged_by[rid] == t_row:
                        del merged_by[rid]
                        applied_rows += 1

    merged_rows = [merged_by[k] for k in sorted(merged_by.keys(), key=lambda s: s.encode("utf-8"))]
    out_raw = byml_codec.dump({**header_doc, "root": merged_rows})
    write_maybe_zstd(out_p, out_raw, base_cctx or first_cctx or codecs.cctx_zs, codecs)
    return len(out_raw), max_in, applied_rows


def repair_xlink_call_hashes(raw: bytes) -> bytes:
    """Repair stale ``call[6]`` key CRC32s in hex-edited XLNK (``ELink2``/``SLink2``) buffers."""
    return xlink.repair_call_hashes(raw)


def _elink_has_child_ice_shell(raw_elink: bytes, base_raw: Optional[bytes] = None) -> bool:
    """Return True if ``Player`` in ``raw_elink`` has grafted ``Condition_Frozen`` ice-shell effects."""
    try:
        player = xlink.Xlink(raw_elink).user("Player")
        idx = player.top_call("Condition_Frozen")
        if len(player.tree(idx)) > 1:
            return True
        if base_raw is not None:
            return xlink.call_tree(raw_elink, "Player", ("Condition_Frozen",)) != xlink.call_tree(
                base_raw, "Player", ("Condition_Frozen",)
            )
    except Exception:
        return False
    return False


def merge_elink_layers(
    base_p: Optional[str],
    non_rando_paths: Sequence[str],
    rando_p: Optional[str],
    out_p: str,
    codecs: CodecBundle,
    *,
    nabooru_scale: Optional[float] = None,
) -> int:
    """Merge character/mod ``ELink2`` tables with randomizer glow users and ice-trap shells."""
    valid_non_rando = [p for p in non_rando_paths if p and os.path.isfile(p)]
    has_rando = bool(rando_p and os.path.isfile(rando_p))
    has_base = bool(base_p and os.path.isfile(base_p))

    base_raw_opt: Optional[bytes] = None
    base_cctx: Optional[zstd.ZstdCompressor] = None
    if has_base:
        base_raw_opt, base_cctx = read_maybe_zstd(base_p, codecs)  # type: ignore[arg-type]

    if valid_non_rando:
        cur_raw, cur_cctx = read_maybe_zstd(valid_non_rando[-1], codecs)
    elif has_rando:
        cur_raw, cur_cctx = read_maybe_zstd(rando_p, codecs)  # type: ignore[arg-type]
    elif base_raw_opt is not None:
        cur_raw, cur_cctx = base_raw_opt, base_cctx
    else:
        raise ValueError("merge_elink_layers called without any existing ELink2 source")

    cur_raw = repair_xlink_call_hashes(cur_raw)

    if valid_non_rando and has_rando:
        rando_raw, _ = read_maybe_zstd(rando_p, codecs)  # type: ignore[arg-type]
        rando_raw = repair_xlink_call_hashes(rando_raw)
        try:
            from oot_rando.patching.item_effects import RANDO_GLOW_USERS, patch_elink_table
        except ImportError:
            RANDO_GLOW_USERS = ()
            patch_elink_table = None
        if patch_elink_table is not None and RANDO_GLOW_USERS:
            rando_hashes = set(xlink.Xlink(rando_raw).hashes)
            wanted_glow = [u for u in RANDO_GLOW_USERS if zlib.crc32(u.encode()) in rando_hashes]
            if wanted_glow:
                cur_raw = patch_elink_table(cur_raw, wanted_glow)

        if _elink_has_child_ice_shell(rando_raw, base_raw_opt):
            from oot_rando.patching.fake_traps import child_ice_shell

            cur_raw = child_ice_shell(cur_raw)

    if nabooru_scale is not None:
        try:
            from oot_rando.patching.fake_traps import adult_nabooru_ice_shell

            cur_raw = adult_nabooru_ice_shell(cur_raw, scale=nabooru_scale)
        except ImportError:
            pass

    write_maybe_zstd(out_p, cur_raw, base_cctx or cur_cctx or codecs.cctx_zs, codecs)
    return len(cur_raw)
