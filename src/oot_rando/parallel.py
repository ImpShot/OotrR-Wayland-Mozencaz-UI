"""Dynamic concurrency helpers that scale safely from 2-core laptops to 8+ core desktops."""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
from typing import Tuple


def cpu_count() -> int:
    return max(1, os.cpu_count() or 1)


def io_workers(task_count: int = 16, *, min_tasks: int = 4) -> int:
    """Thread count for I/O-bound work (file copies, staging, hashing). Safe even on 2-core CPUs."""
    if task_count < min_tasks:
        return 1
    cores = cpu_count()
    return min(task_count, min(8, max(2, cores)))


def cpu_workers(task_count: int = 32, *, min_tasks: int = 16) -> int:
    """Worker count for CPU-bound work (asset/actor patching). Leaves headroom for OS and UI."""
    if task_count < min_tasks:
        return 1
    cores = cpu_count()
    if cores <= 2:
        return 1
    if cores <= 4:
        return min(task_count, 2)
    return min(task_count, min(12, cores - 2))


def parallel_copy_tree(src_dir: str, dst_dir: str) -> int:
    """Copy a directory tree (dirs_exist_ok=True) using a thread pool for file I/O."""
    src_root = Path(src_dir)
    dst_root = Path(dst_dir)
    if not src_root.is_dir():
        return 0

    pairs: list[Tuple[str, str]] = []
    dirs_to_make: set[str] = {str(dst_root)}
    for root, _dirs, files in os.walk(src_root):
        rel = os.path.relpath(root, src_root)
        target_dir = dst_root if rel == "." else (dst_root / rel)
        dirs_to_make.add(str(target_dir))
        for fname in files:
            pairs.append((os.path.join(root, fname), os.path.join(str(target_dir), fname)))

    for d in sorted(dirs_to_make):
        os.makedirs(d, exist_ok=True)

    workers = io_workers(len(pairs), min_tasks=8)
    if workers <= 1:
        for s_p, d_p in pairs:
            shutil.copy2(s_p, d_p)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(lambda pair: shutil.copy2(pair[0], pair[1]), pairs))
    return len(pairs)
