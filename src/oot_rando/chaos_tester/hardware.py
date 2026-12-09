"""Local hardware, memory, CUDA toolchain, and .nup game-archive discovery.

100% offline — uses only OS procfs/sysconf, local filesystem checks, and optional
CUDA runtime probing via ctypes. Never makes any network calls.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Optional


@dataclass(frozen=True)
class HardwareProfile:
    cpu_model: str
    logical_threads: int
    physical_cores: int
    l3_cache_desc: str
    is_x3d_cpu: bool
    ram_total_gb: float
    ram_available_gb: float
    gpu_available: bool
    gpu_name: str
    gpu_vram_gb: float
    gpu_sm_count: int
    gpu_compute_cap: str
    nvcc_path: str
    cuda_arch_flag: str
    recommended_cpu_workers: int
    recommended_ram_budget_gb: int

    def to_dict(self) -> dict:
        return asdict(self)


def read_memory_telemetry_gb() -> tuple[float, float, float]:
    """Return ``(total_gb, available_gb, current_process_rss_gb)``."""
    total_kb = 0
    avail_kb = 0
    rss_kb = 0
    if Path("/proc/meminfo").is_file():
        try:
            for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("MemTotal:"):
                    total_kb = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    avail_kb = int(line.split()[1])
        except OSError:
            pass
    if Path("/proc/self/status").is_file():
        try:
            for line in Path("/proc/self/status").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("VmRSS:"):
                    rss_kb = int(line.split()[1])
                    break
        except OSError:
            pass
    if total_kb <= 0 and hasattr(os, "sysconf"):
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_size > 0:
                total_kb = (pages * page_size) // 1024
                avail_kb = total_kb // 2
        except (ValueError, OSError):
            pass
    to_gb = 1.0 / (1024.0 * 1024.0)
    return round(total_kb * to_gb, 2), round(avail_kb * to_gb, 2), round(rss_kb * to_gb, 3)


def find_nvcc() -> str:
    """Locate a local ``nvcc`` binary without touching network resources."""
    env_cuda = os.environ.get("CUDA_HOME") or os.environ.get("CUDA_PATH")
    candidates = []
    if env_cuda:
        candidates.append(str(Path(env_cuda) / "bin" / ("nvcc.exe" if sys.platform.startswith("win") else "nvcc")))
    which_nvcc = shutil.which("nvcc")
    if which_nvcc:
        candidates.append(which_nvcc)
    candidates.extend([
        "/opt/cuda/bin/nvcc",
        "/usr/local/cuda/bin/nvcc",
        "/usr/bin/nvcc",
    ])
    for cand in candidates:
        p = Path(cand)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return ""


def _probe_cpu_linux() -> tuple[str, int, str]:
    model = platform.processor() or "Unknown CPU"
    phys_cores = 0
    l3_desc = ""
    if Path("/proc/cpuinfo").is_file():
        core_pairs = set()
        phys_id = "0"
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" not in line:
                    continue
                k, v = [part.strip() for part in line.split(":", 1)]
                if k == "model name" and v:
                    model = v
                elif k == "physical id":
                    phys_id = v
                elif k == "core id":
                    core_pairs.add((phys_id, v))
            phys_cores = len(core_pairs)
        except OSError:
            pass
    cache_dir = Path("/sys/devices/system/cpu/cpu0/cache")
    if cache_dir.is_dir():
        for idx_dir in sorted(cache_dir.glob("index*")):
            try:
                level = (idx_dir / "level").read_text().strip()
                if level == "3":
                    size = (idx_dir / "size").read_text().strip()
                    l3_desc = f"L3 {size} per CCD" if "X3D" in model.upper() else f"L3 {size}"
                    break
            except OSError:
                continue
    return model, phys_cores, l3_desc


def _probe_nvidia_gpu() -> tuple[bool, str, float, int, str]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return False, "", 0.0, 0, ""
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name,memory.total,compute_cap", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return False, "", 0.0, 0, ""
        first = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        if len(parts) < 3:
            return False, "", 0.0, 0, ""
        name = parts[0]
        vram_gb = round(float(parts[1]) / 1024.0, 2)
        cc = parts[2]
        sm_est = 84 if "5080" in name else 0
        return True, name, vram_gb, sm_est, cc
    except Exception:
        return False, "", 0.0, 0, ""


def bundled_cuda_so_path() -> Path:
    return Path(__file__).resolve().parent / "libchaos_cuda_bundled.so"


def detect_hardware() -> HardwareProfile:
    logical = os.cpu_count() or 4
    model, phys, l3_desc = _probe_cpu_linux()
    if phys <= 0:
        phys = max(1, logical // 2)
    is_x3d = "X3D" in model.upper()
    if is_x3d and not l3_desc:
        l3_desc = "3D V-Cache"
    ram_total, ram_avail, _ = read_memory_telemetry_gb()
    gpu_ok, gpu_name, vram_gb, sm_cnt, cc = _probe_nvidia_gpu()
    nvcc = find_nvcc()
    arch_flag = ""
    if gpu_ok and cc and "." in cc:
        maj, min_v = cc.split(".", 1)
        if maj.isdigit() and min_v.isdigit():
            arch_flag = f"sm_{maj}{min_v}"
    if not arch_flag and gpu_ok:
        arch_flag = "sm_89"

    # Leave 2 logical threads free for desktop compositor / GUI responsiveness by default on 32T rigs,
    # while allowing user to dial all the way up to 32.
    rec_workers = max(2, logical - 2) if logical >= 16 else max(1, logical - 1)
    if ram_total >= 48.0:
        rec_ram_gb = min(36, max(16, int(ram_avail * 0.65)))
    elif ram_total >= 24.0:
        rec_ram_gb = min(16, max(8, int(ram_avail * 0.55)))
    else:
        rec_ram_gb = max(4, int(max(4.0, ram_avail * 0.45)))

    has_cuda_backend = bool(nvcc or bundled_cuda_so_path().is_file())
    return HardwareProfile(
        cpu_model=model,
        logical_threads=logical,
        physical_cores=phys,
        l3_cache_desc=l3_desc,
        is_x3d_cpu=is_x3d,
        ram_total_gb=ram_total,
        ram_available_gb=ram_avail,
        gpu_available=bool(gpu_ok and has_cuda_backend),
        gpu_name=gpu_name,
        gpu_vram_gb=vram_gb,
        gpu_sm_count=sm_cnt,
        gpu_compute_cap=cc,
        nvcc_path=nvcc,
        cuda_arch_flag=arch_flag,
        recommended_cpu_workers=rec_workers,
        recommended_ram_budget_gb=rec_ram_gb,
    )


def resolve_writable_base_dir(repo_root: Optional[Path] = None) -> Path:
    """Resolve a user-writable base directory (outside read-only SquashFS when running as AppImage)."""
    if getattr(sys, "frozen", False):
        appimage = os.environ.get("APPIMAGE")
        exe_path = Path(appimage).resolve() if appimage else Path(sys.executable).resolve()
        cand_dir = exe_path.parent
        if os.access(cand_dir, os.W_OK):
            return cand_dir
        fallback = Path.home() / "OoTR-Chaos-Studio"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback
    return (repo_root or Path(__file__).resolve().parents[3]).resolve()


def discover_default_nup(repo_root: Optional[Path] = None) -> Optional[Path]:
    """Auto-discover a local OoT Remake ``.nup`` file without modifying anything."""
    env_nup = os.environ.get("OOT_NUP")
    if env_nup and Path(env_nup).is_file():
        return Path(env_nup).resolve()

    # Check user's saved GUI state files if present
    cfg_roots = [
        Path.home() / ".config" / "oot-randomizer",
        Path.home() / ".local" / "share" / "oot-randomizer",
    ]
    if sys.platform.startswith("win") and os.environ.get("APPDATA"):
        cfg_roots.insert(0, Path(os.environ["APPDATA"]) / "oot-randomizer")
    for cfg_dir in cfg_roots:
        if not cfg_dir.is_dir():
            continue
        for jf in sorted(cfg_dir.glob("*.json")):
            try:
                data = json.loads(jf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    for key in ("nup_path", "game_nup", "nup", "last_nup"):
                        val = data.get(key)
                        if isinstance(val, str) and val.endswith(".nup") and Path(val).is_file():
                            return Path(val).resolve()
            except Exception:
                continue

    root = resolve_writable_base_dir(repo_root)
    search_dirs = [
        Path.cwd(),
        root,
        root.parent,
        root.parent / "goodzeldanup",
        Path.home() / "Games",
        Path.home() / "Downloads",
    ]
    # Also scan mounted /run/media/$USER/* shallowly on Linux for portable AppImage convenience
    user_media = Path("/run/media") / os.environ.get("USER", "")
    if user_media.is_dir():
        try:
            for mnt in sorted(user_media.iterdir()):
                if mnt.is_dir():
                    search_dirs.append(mnt)
                    search_dirs.append(mnt / "goodzeldanup")
        except OSError:
            pass
    for d in search_dirs:
        if not d.is_dir():
            continue
        try:
            for cand in sorted(d.glob("*.nup")):
                if cand.is_file():
                    return cand.resolve()
            for sub in sorted(d.iterdir()):
                if sub.is_dir() and not sub.name.startswith("."):
                    for cand in sorted(sub.glob("*.nup")):
                        if cand.is_file():
                            return cand.resolve()
        except OSError:
            continue
    return None
