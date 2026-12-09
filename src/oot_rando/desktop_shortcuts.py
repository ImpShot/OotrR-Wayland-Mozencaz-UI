# Cross-platform Start Menu (.lnk on Windows) and XDG Application Menu (.desktop on Linux) shortcuts.
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

from oot_rando.paths import FROZEN, app_dir, resource, state_dir

DESKTOP_ID = "oot-randomizer"
SHORTCUT_NAME = "OoT Randomizer"
SHORTCUT_COMMENT = "The Legend of Zelda: Ocarina of Time Remake Randomizer & Mod Studio"
LINUX_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)

_NL = chr(10)
_DQ = chr(34)
_SQ = chr(39)
_BS = chr(92)
_BT = chr(96)
_DESKTOP_SPECIAL = set(" $><~|&;*?#()" + _DQ + _SQ + _BS + _BT)


def resolve_launch_target(
    *,
    frozen_override: Optional[bool] = None,
    executable_override: Optional[Path] = None,
    project_root_override: Optional[Path] = None,
) -> Tuple[Path, List[str], Path]:
    is_frozen = FROZEN if frozen_override is None else bool(frozen_override)
    exe = (executable_override or Path(sys.executable)).resolve()
    if is_frozen:
        return exe, [], exe.parent

    root = (project_root_override or app_dir()).resolve()
    if sys.platform == "win32" and exe.name.lower() == "python.exe":
        pyw = exe.with_name("pythonw.exe")
        if pyw.is_file():
            exe = pyw
    launcher_py = root / "packaging" / "launcher.py"
    if launcher_py.is_file():
        return exe, [str(launcher_py)], root
    return exe, ["-m", "oot_rando"], root


def format_desktop_exec_arg(arg: str) -> str:
    # Escape percent signs first per Freedesktop Desktop Entry Specification
    escaped_pct = str(arg).replace("%", "%%")
    if not escaped_pct or any(ch in _DESKTOP_SPECIAL for ch in escaped_pct):
        inner = (
            escaped_pct.replace(_BS, _BS + _BS)
            .replace(_DQ, _BS + _DQ)
            .replace(_BT, _BS + _BT)
            .replace("$", _BS + "$")
        )
        return _DQ + inner + _DQ
    return escaped_pct


def build_linux_desktop_entry(
    target_exe: Path,
    args: List[str],
    working_dir: Path,
    icon_value: str = DESKTOP_ID,
) -> str:
    exec_parts = [format_desktop_exec_arg(str(target_exe))] + [format_desktop_exec_arg(a) for a in args]
    exec_line = " ".join(exec_parts)
    # Path= in .desktop files is a raw string (never wrap in quotes even if spaces exist)
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        "Name=" + SHORTCUT_NAME,
        "GenericName=Ocarina of Time Randomizer",
        "Comment=" + SHORTCUT_COMMENT,
        "Exec=" + exec_line,
        "Path=" + str(working_dir),
        "Icon=" + str(icon_value),
        "Terminal=false",
        "Categories=Game;Utility;",
        "StartupNotify=true",
        "StartupWMClass=" + DESKTOP_ID,
        "Keywords=zelda;oot;randomizer;longshot;midna;",
    ]
    return _NL.join(lines) + _NL


def _linux_data_home(xdg_data_home: Optional[Path] = None) -> Path:
    if xdg_data_home is not None:
        return Path(xdg_data_home)
    env_val = (os.environ.get("XDG_DATA_HOME") or "").strip()
    if env_val:
        return Path(env_val).expanduser()
    return Path.home() / ".local" / "share"


def _windows_programs_dir(programs_dir_override: Optional[Path] = None) -> Path:
    if programs_dir_override is not None:
        return Path(programs_dir_override)
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            # FOLDERID_Programs = {A77F5D77-2E2B-44C3-A6A2-ABA601054A51}
            fid = _GUID(
                0xA77F5D77,
                0x2E2B,
                0x44C3,
                (ctypes.c_ubyte * 8)(0xA6, 0xA2, 0xAB, 0xA6, 0x01, 0x05, 0x4A, 0x51),
            )
            ptr = ctypes.c_wchar_p()
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(ptr))
            if hr == 0 and ptr.value:
                resolved = Path(ptr.value)
                ctypes.windll.ole32.CoTaskMemFree(ptr)
                return resolved
        except Exception:
            pass
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def shortcut_file_path(
    *,
    platform_override: Optional[str] = None,
    xdg_data_home: Optional[Path] = None,
    programs_dir: Optional[Path] = None,
) -> Optional[Path]:
    plat = platform_override or sys.platform
    if plat == "win32":
        return _windows_programs_dir(programs_dir) / (SHORTCUT_NAME + ".lnk")
    if plat.startswith("linux"):
        return _linux_data_home(xdg_data_home) / "applications" / (DESKTOP_ID + ".desktop")
    return None


def shortcut_status(
    *,
    platform_override: Optional[str] = None,
    xdg_data_home: Optional[Path] = None,
    programs_dir: Optional[Path] = None,
) -> Dict[str, object]:
    plat = platform_override or sys.platform
    spath = shortcut_file_path(
        platform_override=plat,
        xdg_data_home=xdg_data_home,
        programs_dir=programs_dir,
    )
    if spath is None:
        return {
            "supported": False,
            "exists": False,
            "path": "",
            "kind_label": "Application shortcut",
        }
    kind_label = "Start Menu shortcut" if plat == "win32" else "Application launcher shortcut"
    return {
        "supported": True,
        "exists": spath.is_file(),
        "path": str(spath),
        "kind_label": kind_label,
    }


def _icon_source(filename: str) -> Optional[Path]:
    cand = resource("gui_qt", "icons", filename)
    if cand.is_file():
        return cand
    local = Path(__file__).resolve().parent / "gui_qt" / "icons" / filename
    return local if local.is_file() else None


def _refresh_linux_desktop_caches(apps_dir: Path, icons_root: Path) -> None:
    try:
        from oot_rando.native_dialogs import clean_native_env
        env = clean_native_env()
    except Exception:
        env = os.environ.copy()

    clean_path = env.get("PATH")
    udd = shutil.which("update-desktop-database", path=clean_path) or shutil.which("update-desktop-database")
    if udd and apps_dir.is_dir():
        try:
            subprocess.run(
                [udd, str(apps_dir)],
                env=env,
                timeout=5,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                errors="replace",
            )
        except Exception:
            pass

    guic = shutil.which("gtk-update-icon-cache", path=clean_path) or shutil.which("gtk-update-icon-cache")
    if guic and (icons_root / "index.theme").is_file():
        try:
            subprocess.run(
                [guic, "-f", "-t", str(icons_root)],
                env=env,
                timeout=5,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                errors="replace",
            )
        except Exception:
            pass


def install_start_menu_shortcut(
    *,
    platform_override: Optional[str] = None,
    xdg_data_home: Optional[Path] = None,
    programs_dir: Optional[Path] = None,
    state_dir_override: Optional[Path] = None,
    frozen_override: Optional[bool] = None,
    executable_override: Optional[Path] = None,
    project_root_override: Optional[Path] = None,
) -> Dict[str, str]:
    plat = platform_override or sys.platform
    target_exe, args, work_dir = resolve_launch_target(
        frozen_override=frozen_override,
        executable_override=executable_override,
        project_root_override=project_root_override,
    )

    if plat == "win32":
        dest_lnk = shortcut_file_path(platform_override="win32", programs_dir=programs_dir)
        assert dest_lnk is not None
        dest_lnk.parent.mkdir(parents=True, exist_ok=True)

        # Copy triforce.ico into permanent state_dir so _MEIPASS cleanup never breaks the icon
        st_root = Path(state_dir_override) if state_dir_override is not None else state_dir()
        st_root.mkdir(parents=True, exist_ok=True)
        perm_ico = st_root / "triforce.ico"
        src_ico = _icon_source("triforce.ico")
        if src_ico is not None:
            shutil.copy2(src_ico, perm_ico)

        is_frozen = FROZEN if frozen_override is None else bool(frozen_override)
        if perm_ico.is_file():
            icon_loc = str(perm_ico) + ",0"
        elif is_frozen:
            icon_loc = str(target_exe) + ",0"
        else:
            icon_loc = ""

        win_args = " ".join(
            (_DQ + a.replace(_DQ, _BS + _DQ) + _DQ) if (" " in a or _DQ in a) else a
            for a in args
        )

        ps_exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
        ps_script = (
            "$ErrorActionPreference = " + _SQ + "Stop" + _SQ + "; "
            "$ws = New-Object -ComObject WScript.Shell; "
            "$sc = $ws.CreateShortcut($env:OOTR_LNK_PATH); "
            "$sc.TargetPath = $env:OOTR_TARGET; "
            "$sc.Arguments = $env:OOTR_ARGS; "
            "$sc.WorkingDirectory = $env:OOTR_WORKDIR; "
            "$sc.Description = $env:OOTR_DESC; "
            "if ($env:OOTR_ICON) { $sc.IconLocation = $env:OOTR_ICON }; "
            "$sc.Save()"
        )
        env = os.environ.copy()
        env["OOTR_LNK_PATH"] = str(dest_lnk)
        env["OOTR_TARGET"] = str(target_exe)
        env["OOTR_ARGS"] = win_args
        env["OOTR_WORKDIR"] = str(work_dir)
        env["OOTR_DESC"] = SHORTCUT_COMMENT
        env["OOTR_ICON"] = icon_loc

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "PowerShell shortcut creation failed").strip()
            raise RuntimeError("Could not create Start Menu shortcut: " + detail)
        return {"path": str(dest_lnk), "icon": icon_loc}

    if plat.startswith("linux"):
        data_home = _linux_data_home(xdg_data_home)
        apps_dir = data_home / "applications"
        icons_root = data_home / "icons" / "hicolor"
        apps_dir.mkdir(parents=True, exist_ok=True)

        installed_icon = False
        for sz in LINUX_ICON_SIZES:
            src_png = _icon_source(f"triforce_{sz}.png")
            if src_png is not None:
                dst_png = icons_root / f"{sz}x{sz}" / "apps" / (DESKTOP_ID + ".png")
                dst_png.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_png, dst_png)
                installed_icon = True

        src_svg = _icon_source("triforce.svg")
        if src_svg is not None:
            dst_svg = icons_root / "scalable" / "apps" / (DESKTOP_ID + ".svg")
            dst_svg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_svg, dst_svg)
            installed_icon = True

        icon_field = DESKTOP_ID
        if not installed_icon:
            fallback_png = _icon_source("triforce.png")
            if fallback_png is not None:
                st_root = Path(state_dir_override) if state_dir_override is not None else state_dir()
                st_root.mkdir(parents=True, exist_ok=True)
                perm_png = st_root / "triforce.png"
                shutil.copy2(fallback_png, perm_png)
                icon_field = str(perm_png)

        desktop_file = apps_dir / (DESKTOP_ID + ".desktop")
        content = build_linux_desktop_entry(target_exe, args, work_dir, icon_value=icon_field)
        fd, tmp_name = tempfile.mkstemp(prefix=".ootr_desktop_", suffix=".tmp", dir=str(apps_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_name, 0o755)
            os.replace(tmp_name, str(desktop_file))
        except Exception:
            try:
                if os.path.exists(tmp_name):
                    os.remove(tmp_name)
            except OSError:
                pass
            raise

        _refresh_linux_desktop_caches(apps_dir, icons_root)
        return {"path": str(desktop_file), "icon": icon_field}

    raise RuntimeError(f"Start Menu / launcher shortcuts are not supported on platform: {plat}")


def remove_start_menu_shortcut(
    *,
    platform_override: Optional[str] = None,
    xdg_data_home: Optional[Path] = None,
    programs_dir: Optional[Path] = None,
) -> bool:
    plat = platform_override or sys.platform
    spath = shortcut_file_path(
        platform_override=plat,
        xdg_data_home=xdg_data_home,
        programs_dir=programs_dir,
    )
    if spath is None:
        return False
    removed = False
    if spath.is_file() or spath.is_symlink():
        spath.unlink(missing_ok=True)
        removed = True

    if plat.startswith("linux"):
        data_home = _linux_data_home(xdg_data_home)
        icons_root = data_home / "icons" / "hicolor"
        for sz in LINUX_ICON_SIZES:
            cand = icons_root / f"{sz}x{sz}" / "apps" / (DESKTOP_ID + ".png")
            if cand.is_file():
                cand.unlink(missing_ok=True)
        svg_cand = icons_root / "scalable" / "apps" / (DESKTOP_ID + ".svg")
        if svg_cand.is_file():
            svg_cand.unlink(missing_ok=True)
        _refresh_linux_desktop_caches(data_home / "applications", icons_root)

    return removed
