"""Python ``ctypes`` bridge & automatic ``nvcc`` builder for ``cuda_solver.cu``.

Compiles ``cuda_solver.cu`` into ``~/.cache/oot-randomizer/chaos_cuda/libchaos_cuda_<hash>.so``
using the local CUDA toolkit (e.g. ``/opt/cuda/bin/nvcc -O3 -arch=sm_120`` on RTX 5080)
and exposes zero-dependency batch execution + bit-exact ``sweep()`` parity verification.
"""
from __future__ import annotations

from array import array
import ctypes
from dataclasses import dataclass
import hashlib
from pathlib import Path
import subprocess
import sys
from typing import Any

from oot_rando.chaos_tester.bytecode import CompiledArchetype, NONE_ITEM
from oot_rando.chaos_tester.hardware import detect_hardware, find_nvcc
from oot_rando.chaos_tester.tuner import SphereTuningConfig

PLACE_WORDS = 128


class CArchHeader(ctypes.Structure):
    _fields_ = [
        ("num_items", ctypes.c_uint32),
        ("num_regions", ctypes.c_uint32),
        ("num_places", ctypes.c_uint32),
        ("num_logic_locs", ctypes.c_uint32),
        ("mask_words", ctypes.c_uint32),
        ("root_region_id", ctypes.c_uint32),
        ("triforce_id", ctypes.c_uint32),
        ("time_travel_id", ctypes.c_uint32),
        ("heart_container_id", ctypes.c_uint32),
        ("poh_id", ctypes.c_uint32),
        ("poh_tcg_id", ctypes.c_uint32),
        ("castle_junk_item_id", ctypes.c_uint32),
        ("check_child_door", ctypes.c_uint32),
        ("full_accessibility", ctypes.c_uint32),
        ("total_traps", ctypes.c_uint32),
        ("num_bottles", ctypes.c_uint32),
        ("num_stones", ctypes.c_uint32),
        ("num_medallions", ctypes.c_uint32),
        ("num_souls", ctypes.c_uint32),
        ("num_door_goals", ctypes.c_uint32),
        ("num_bundles", ctypes.c_uint32),
        ("num_vmems", ctypes.c_uint32),
        ("num_virts", ctypes.c_uint32),
        ("num_vrules", ctypes.c_uint32),
        ("num_castle_junk", ctypes.c_uint32),
        ("num_non_prog_rd", ctypes.c_uint32),
        ("num_prog_items", ctypes.c_uint32),
        ("num_unique_prog", ctypes.c_uint32),
        ("num_progs", ctypes.c_uint32),
        ("rpn_len", ctypes.c_uint32),
    ]


class CSphereTuneParams(ctypes.Structure):
    _fields_ = [
        ("enabled", ctypes.c_uint32),
        ("deep_bias_pct", ctypes.c_uint32),
        ("routing_mode", ctypes.c_uint32),
        ("witness_mode", ctypes.c_uint32),
        ("sphere0_prog_cap", ctypes.c_uint32),
        ("best_of_k", ctypes.c_uint32),
        ("target_spheres", ctypes.c_uint32),
    ]


class CSeedGpuResult(ctypes.Structure):
    _fields_ = [
        ("ok", ctypes.c_uint8),
        ("fail_code", ctypes.c_uint8),
        ("attempts", ctypes.c_uint16),
        ("swaps", ctypes.c_uint16),
        ("spheres", ctypes.c_uint16),
        ("unreachable_count", ctypes.c_uint16),
        ("bottleneck_u_idx", ctypes.c_uint16),
        ("first_missing_ll", ctypes.c_uint16),
        ("pad", ctypes.c_uint16),
    ]


FAIL_CODE_LABELS = {
    0: "ok",
    1: "no_dungeon_slot",
    2: "no_reachable_progression_slot",
    3: "child_door_of_time_missing",
    4: "triforce_not_reached",
    5: "unreachable_enemy_or_npc_soul",
    6: "unreachable_in_logic_location",
}


@dataclass(frozen=True)
class PackedArchetypeBlob:
    header: CArchHeader
    offsets: Any   # (ctypes.c_uint64 * 45)
    blob: bytes


def pack_archetype_for_cuda(arch: CompiledArchetype) -> PackedArchetypeBlob:
    """Serialize ``CompiledArchetype`` arrays into an 8-byte aligned contiguous byte buffer."""
    buf = bytearray()
    offsets_list: list[int] = []

    def _append_bytes(raw: bytes) -> None:
        pad = (-len(buf)) & 7
        if pad:
            buf.extend(b"\x00" * pad)
        offsets_list.append(len(buf))
        buf.extend(raw if raw else b"\x00\x00\x00\x00\x00\x00\x00\x00")

    def _u32(seq: list[int]) -> None:
        _append_bytes(array("I", seq).tobytes())

    def _u16(seq: list[int]) -> None:
        _append_bytes(array("H", seq).tobytes())

    def _u8(seq: list[int]) -> None:
        _append_bytes(bytes(seq))

    bundle_flat: list[int] = []
    for s, d, m in arch.bundles:
        bundle_flat.extend((s, d, m))

    _u32(arch.bottle_ids)                    # 0
    _u32(arch.stone_ids)                     # 1
    _u32(arch.medallion_ids)                 # 2
    _u32(arch.soul_ids)                      # 3
    _u32(arch.door_goal_ids)                 # 4
    _u32(bundle_flat)                        # 5
    _u16(arch.starting_counts)               # 6
    _u8(arch.time_region_flags)              # 7
    _u32(arch.exit_offsets)                  # 8
    _u32(arch.exit_targets)                  # 9
    _u32(arch.exit_progs)                    # 10
    _u32(arch.event_offsets)                 # 11
    _u32(arch.event_items)                   # 12
    _u32(arch.event_progs)                   # 13
    _u32(arch.reg_loc_offsets)               # 14
    _u32(arch.reg_loc_place_ids)             # 15
    _u32(arch.reg_loc_progs)                 # 16
    _u8(arch.vmem_kinds)                     # 17
    _u32(arch.vmem_arg0)                     # 18
    _u32(arch.vmem_arg1)                     # 19
    _u32(arch.vmem_arg2)                     # 20
    _u32(arch.soul_req_pool)                 # 21
    _u32(arch.aploc_rule_regs)               # 22
    _u32(arch.aploc_rule_progs)              # 23
    _u32(arch.virt_place_ids)                # 24
    _u32(arch.virt_mem_offsets)              # 25
    _u32(arch.virt_mem_indices)              # 26
    _u32(arch.vrule_place_ids)               # 27
    _u32(arch.vrule_progs)                   # 28
    _u16(arch.base_place_items)              # 29
    _u32(arch.logic_loc_place_ids)           # 30
    _u32(arch.trap_loc_mask)                 # 31
    _u32(arch.castle_junk_indices)           # 32
    _u32(arch.non_prog_rd_items)             # 33
    _u32(arch.non_prog_rd_elig_masks)        # 34
    _u16(arch.prog_items)                    # 35
    _u32(arch.unique_prog_items)             # 36
    _u32(arch.unique_prog_elig_masks)        # 37
    _u32(arch.unique_prog_witness_masks)     # 38
    _u8(arch.unique_prog_restricted)         # 39
    _u32(arch.unique_prog_elig_len)          # 40
    _u32(arch.unique_prog_witness_len)       # 41
    _u32(arch.prog_offsets)                  # 42
    _u32(arch.prog_lengths)                  # 43
    _u32(arch.rpn_stream)                    # 44

    assert len(offsets_list) == 45
    c_offsets = (ctypes.c_uint64 * 45)(*offsets_list)

    hdr = CArchHeader(
        num_items=len(arch.item_names),
        num_regions=len(arch.region_names),
        num_places=len(arch.place_names),
        num_logic_locs=len(arch.logic_loc_gids),
        mask_words=arch.mask_words,
        root_region_id=arch.root_region_id,
        triforce_id=arch.triforce_id,
        time_travel_id=arch.time_travel_id,
        heart_container_id=arch.heart_container_id,
        poh_id=arch.poh_id,
        poh_tcg_id=arch.poh_tcg_id,
        castle_junk_item_id=arch.castle_junk_item_id,
        check_child_door=1 if arch.check_child_door else 0,
        full_accessibility=1 if arch.full_accessibility else 0,
        total_traps=arch.total_traps,
        num_bottles=len(arch.bottle_ids),
        num_stones=len(arch.stone_ids),
        num_medallions=len(arch.medallion_ids),
        num_souls=len(arch.soul_ids),
        num_door_goals=len(arch.door_goal_ids),
        num_bundles=len(arch.bundles),
        num_vmems=len(arch.vmem_kinds),
        num_virts=len(arch.virt_place_ids),
        num_vrules=len(arch.vrule_place_ids),
        num_castle_junk=len(arch.castle_junk_indices),
        num_non_prog_rd=len(arch.non_prog_rd_items),
        num_prog_items=len(arch.prog_items),
        num_unique_prog=len(arch.unique_prog_items),
        num_progs=len(arch.prog_offsets),
        rpn_len=len(arch.rpn_stream),
    )
    return PackedArchetypeBlob(header=hdr, offsets=c_offsets, blob=bytes(buf))


def build_cuda_library(arch_flag: str | None = None) -> Path:
    """Return bundled pre-compiled CUDA fatbin ``.so`` if up-to-date, else compile via local ``nvcc``."""
    here = Path(__file__).resolve().parent
    bundled = here / "libchaos_cuda_bundled.so"
    cu_src = here / "cuda_solver.cu"
    if bundled.is_file():
        if getattr(sys, "frozen", False) or not cu_src.is_file():
            return bundled
        if bundled.stat().st_mtime >= cu_src.stat().st_mtime:
            return bundled
    nvcc = find_nvcc()
    if not nvcc:
        if bundled.is_file():
            return bundled
        raise RuntimeError("Neither bundled libchaos_cuda_bundled.so nor nvcc compiler found.")
    hw = detect_hardware()
    target_arch = arch_flag or hw.cuda_arch_flag or "sm_89"
    digest = hashlib.sha256(cu_src.read_bytes() + f"|{target_arch}|{nvcc}".encode()).hexdigest()[:16]
    cache_dir = Path.home() / ".cache" / "oot-randomizer" / "chaos_cuda"
    cache_dir.mkdir(parents=True, exist_ok=True)
    so_path = cache_dir / f"libchaos_cuda_{target_arch}_{digest}.so"
    if so_path.is_file():
        return so_path

    tmp_so = cache_dir / f".tmp_{so_path.name}"
    cmd = [
        nvcc,
        "-O3",
        f"-arch={target_arch}",
        "--shared",
        "-Xcompiler",
        "-fPIC",
        str(cu_src),
        "-o",
        str(tmp_so),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60.0, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"nvcc compilation failed ({target_arch}):\n{proc.stderr or proc.stdout}")
    tmp_so.replace(so_path)
    return so_path


class ChaosCudaSolver:
    """High-throughput RTX 5080 CUDA bytecode solver session."""

    def __init__(self, max_threads: int = 4096, max_results: int = 65536, arch_flag: str | None = None) -> None:
        self.so_path = build_cuda_library(arch_flag=arch_flag)
        self.lib = ctypes.CDLL(str(self.so_path))
        self._bind_signatures()
        name_buf = ctypes.create_string_buffer(128)
        self.max_threads = max_threads
        self.max_results = max_results
        self._ctx = self.lib.chaos_cuda_init(max_threads, max_results, name_buf, 128)
        if not self._ctx:
            raise RuntimeError("Failed to initialize CUDA device context.")
        self.gpu_name = name_buf.value.decode("utf-8", errors="replace")

    def _bind_signatures(self) -> None:
        self.lib.chaos_cuda_init.argtypes = [
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        self.lib.chaos_cuda_init.restype = ctypes.c_void_p

        self.lib.chaos_cuda_free.argtypes = [ctypes.c_void_p]
        self.lib.chaos_cuda_free.restype = None

        self.lib.chaos_cuda_upload_archetype.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_size_t,
        ]
        self.lib.chaos_cuda_upload_archetype.restype = ctypes.c_int

        self.lib.chaos_cuda_verify_sweep.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(CArchHeader),
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint16),
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self.lib.chaos_cuda_verify_sweep.restype = ctypes.c_int

        self.lib.chaos_cuda_run_batch.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(CArchHeader),
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.c_uint64,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(CSphereTuneParams),
            ctypes.POINTER(CSeedGpuResult),
            ctypes.POINTER(ctypes.c_float),
        ]
        self.lib.chaos_cuda_run_batch.restype = ctypes.c_int

    def close(self) -> None:
        if getattr(self, "_ctx", None):
            self.lib.chaos_cuda_free(self._ctx)
            self._ctx = None

    def __del__(self) -> None:
        self.close()

    def verify_sweep_parity(
        self,
        arch: CompiledArchetype,
        placed_gid_to_item: dict[str, str],
        before_adult: bool = False,
        packed: PackedArchetypeBlob | None = None,
    ) -> tuple[set[str], int, bool]:
        """Run ``device_sweep`` on the GPU and return ``(collected_names, spheres, has_triforce)``."""
        pk = packed or pack_archetype_for_cuda(arch)
        rc = self.lib.chaos_cuda_upload_archetype(self._ctx, pk.blob, len(pk.blob))
        if rc != 0:
            raise RuntimeError(f"CUDA archetype upload failed: rc={rc}")

        item_id_of = {n: i for i, n in enumerate(arch.item_names)}
        n_ll = len(arch.logic_loc_gids)
        c_ll = (ctypes.c_uint16 * max(1, n_ll))()
        for idx, gid in enumerate(arch.logic_loc_gids):
            it_name = placed_gid_to_item.get(gid)
            c_ll[idx] = item_id_of[it_name] if (it_name is not None and it_name in item_id_of) else NONE_ITEM

        c_col = (ctypes.c_uint32 * PLACE_WORDS)()
        c_meta = (ctypes.c_uint32 * 2)()
        rc = self.lib.chaos_cuda_verify_sweep(
            self._ctx,
            ctypes.byref(pk.header),
            pk.offsets,
            c_ll,
            1 if before_adult else 0,
            c_col,
            c_meta,
        )
        if rc != 0:
            raise RuntimeError(f"CUDA verify_sweep failed: rc={rc}")

        collected_names: set[str] = set()
        for pid, pname in enumerate(arch.place_names):
            if (c_col[pid >> 5] >> (pid & 31)) & 1:
                collected_names.add(pname)
        return collected_names, int(c_meta[0]), bool(c_meta[1])

    def run_archetype_batch(
        self,
        arch: CompiledArchetype,
        num_seeds: int,
        base_rng_seed: int = 0x202612065080C0DA,
        start_seed_offset: int = 0,
        max_attempts: int = 25,
        packed: PackedArchetypeBlob | None = None,
        sphere_tuning: SphereTuningConfig | None = None,
    ) -> tuple[list[dict[str, Any]], float]:
        """Execute ``num_seeds`` parallel assumed-fill + verification runs on the GPU."""
        pk = packed or pack_archetype_for_cuda(arch)
        rc = self.lib.chaos_cuda_upload_archetype(self._ctx, pk.blob, len(pk.blob))
        if rc != 0:
            raise RuntimeError(f"CUDA archetype upload failed: rc={rc}")

        st = sphere_tuning
        if st is not None and st.enabled and not st.is_baseline():
            c_tune = CSphereTuneParams(
                enabled=1,
                deep_bias_pct=max(0, min(100, int(st.deep_bias_pct))),
                routing_mode=max(0, min(2, int(st.routing_mode))),
                witness_mode=max(0, min(3, int(st.witness_mode))),
                sphere0_prog_cap=max(0, int(st.sphere0_prog_cap)),
                best_of_k=max(1, min(4, int(st.best_of_k))),
                target_spheres=max(0, int(st.target_spheres)),
            )
        else:
            c_tune = CSphereTuneParams(0, 100, 0, 0, 0, 1, 0)

        out_arr = (CSeedGpuResult * num_seeds)()
        kernel_ms = ctypes.c_float(0.0)
        rc = self.lib.chaos_cuda_run_batch(
            self._ctx,
            ctypes.byref(pk.header),
            pk.offsets,
            ctypes.c_uint64(base_rng_seed & 0xFFFFFFFFFFFFFFFF),
            ctypes.c_uint32(start_seed_offset),
            ctypes.c_uint32(num_seeds),
            ctypes.c_uint32(max_attempts),
            ctypes.byref(c_tune),
            out_arr,
            ctypes.byref(kernel_ms),
        )
        if rc != 0:
            raise RuntimeError(f"CUDA run_batch failed: rc={rc}")

        decoded: list[dict[str, Any]] = []
        u_items = arch.unique_prog_items
        it_names = arch.item_names
        ll_gids = arch.logic_loc_gids
        for i in range(num_seeds):
            r = out_arr[i]
            b_item = (
                it_names[u_items[r.bottleneck_u_idx]]
                if r.bottleneck_u_idx < len(u_items)
                else ""
            )
            miss_gid = (
                ll_gids[r.first_missing_ll]
                if r.first_missing_ll < len(ll_gids)
                else ""
            )
            decoded.append({
                "ok": bool(r.ok),
                "fail_code": int(r.fail_code),
                "fail_label": FAIL_CODE_LABELS.get(int(r.fail_code), f"code_{r.fail_code}"),
                "attempts": int(r.attempts),
                "swaps": int(r.swaps),
                "spheres": int(r.spheres),
                "unreachable_count": int(r.unreachable_count),
                "bottleneck_item": b_item,
                "first_missing_gid": miss_gid,
                "seed_offset": start_seed_offset + i,
            })
        return decoded, float(kernel_ms.value)
