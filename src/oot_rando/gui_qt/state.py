# Shared application state for the native PySide6 OoT Randomizer shell.
from datetime import datetime
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from oot_rando import pc_port
from oot_rando.logic import rando_options
from oot_rando.patching.item_toasts import (
    DEFAULT_TOAST_DURATION,
    normalize_toast_duration,
    normalize_toast_placement,
)
from oot_rando.patching.randomize_kokiri import TITLE
from oot_rando.paths import data_dir, state_dir
from oot_rando.tracker import auto_tracker

STATE = state_dir()
ARCHIVE = data_dir() / "seeds-uninstalled"

OVERLAY_THEME_PRESETS: Dict[str, Tuple[str, str, str, str]] = {
    "default": ("#11161d", "#2b3748", "#4fd1c5", "#f3f6fa"),
    "twilight": ("#161124", "#4a3570", "#b88cff", "#f4efff"),
    "kokiri": ("#0c1813", "#d9b13b", "#a2e2b8", "#f5f5f5"),
    "sheikah": ("#0d1924", "#2c6e8f", "#4fd1ff", "#eaf7ff"),
    "crimson": ("#1f1014", "#6e2835", "#ff6b7d", "#fff0f2"),
}

OVERLAY_THEME_LABELS: List[Tuple[str, str]] = [
    ("default", "Default"),
    ("twilight", "Twilight"),
    ("kokiri", "Kokiri"),
    ("sheikah", "Sheikah"),
    ("crimson", "Crimson"),
]

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def normalize_hud_hex_color(raw: Any, fallback: str) -> str:
    s = str(raw or "").strip()
    if len(s) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in s):
        s = f"#{s}"
    if _HEX_COLOR_RE.match(s):
        return s.lower()
    return fallback.lower()


def detect_hud_theme_preset(bg: str, border: str, accent: str, text: str) -> str:
    quad = (bg.lower(), border.lower(), accent.lower(), text.lower())
    for key, pal in OVERLAY_THEME_PRESETS.items():
        if quad == pal:
            return key
    return "custom"


def _default_eden_mods_dir() -> str:
    appdata = os.environ.get("APPDATA")
    if appdata:
        folder = Path(appdata) / "eden" / "load" / TITLE
        if folder.is_dir():
            return str(folder)
    return ""


def _mods_dir_from_midna_config() -> str:
    try:
        from oot_rando.midnas_devotion.core.config import AppConfig
        cfg = AppConfig()
        for attr in ("live_mods_dir", "game_mods_dir", "mods_dir", "longshot_mods_dir"):
            val = getattr(cfg, attr, "") or ""
            if val and Path(val).is_dir():
                return str(Path(val))
        binary = getattr(cfg, "longshot_binary", "") or ""
        if binary:
            cand = Path(binary).parent / "mods"
            if cand.is_dir():
                return str(cand)
        romfs = getattr(cfg, "romfs_dir", "") or ""
        if romfs:
            cand = Path(romfs).parent / "mods"
            if cand.is_dir():
                return str(cand)
    except Exception:
        pass
    return ""


def _find_nup_near_mods(mods_dir: str) -> str:
    if not mods_dir:
        return ""
    try:
        resolved = pc_port.resolve_stale_nup_path("", mods_dir)
        if resolved and Path(resolved).is_file():
            return str(Path(resolved))
    except Exception:
        pass
    mods_path = Path(mods_dir)
    roots: List[Path] = []
    cur = mods_path.parent if mods_path.name.lower() == "mods" else mods_path
    for _ in range(4):
        if cur not in roots:
            roots.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    try:
        lroot = pc_port.longshot_layout_root(mods_dir)
        if lroot and Path(lroot) not in roots:
            roots.insert(1, Path(lroot))
    except Exception:
        pass
    for root in roots:
        if not root.is_dir():
            continue
        for cand in sorted(root.glob("*.nup")):
            if cand.is_file():
                return str(cand)
        for sub in ("romfs", "game", "data", "Data"):
            sub_dir = root / sub
            if sub_dir.is_dir():
                for cand in sorted(sub_dir.glob("*.nup")):
                    if cand.is_file():
                        return str(cand)
    return ""


class QtAppState(QObject):
    state_changed = Signal()
    mods_dir_changed = Signal(str)
    status_changed = Signal(str)
    busy_changed = Signal(bool)
    turbo_toggled = Signal(bool)
    hud_sections_changed = Signal()
    full_options_changed = Signal(dict)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.app_state: Dict[str, Any] = self.read_app_state()

        self.nup: str = str(self.app_state.get("game_file") or self.app_state.get("nup") or "")
        self.mods: str = str(self.app_state.get("mods_dir") or self.app_state.get("mods") or "")
        self.auto_save: bool = self.app_state.get("auto_save", True) is not False
        self.show_unshuffled: bool = bool(self.app_state.get("show_unshuffled", False))
        self.hud_show_upgrades: bool = self.app_state.get("hud_show_upgrades", True) is not False
        self.hud_show_fairy_rewards: bool = self.app_state.get("hud_show_fairy_rewards", True) is not False
        self.hud_show_rewards: bool = self.app_state.get("hud_show_rewards", True) is not False
        self.hud_show_songs: bool = self.app_state.get("hud_show_songs", True) is not False
        self.hud_show_keys: bool = self.app_state.get("hud_show_keys", True) is not False
        self.hud_show_souls: bool = self.app_state.get("hud_show_souls", True) is not False
        self.hud_show_rupees: bool = self.app_state.get("hud_show_rupees", True) is not False
        self.hud_show_skulltulas: bool = self.app_state.get("hud_show_skulltulas", True) is not False
        self.hud_show_hearts: bool = self.app_state.get("hud_show_hearts", True) is not False
        self.hud_show_magic: bool = self.app_state.get("hud_show_magic", True) is not False
        self.hud_show_heart_pieces: bool = self.app_state.get("hud_show_heart_pieces", True) is not False
        self.hud_show_checks: bool = self.app_state.get("hud_show_checks", True) is not False
        self.hud_bg_opacity: int = max(0, min(90, int(self.app_state.get("hud_bg_opacity", 0) or 0)))
        self.hud_sync_opacity: bool = self.app_state.get("hud_sync_opacity", True) is not False
        self.hud_dungeon_bg_opacity: int = max(0, min(90, int(self.app_state.get("hud_dungeon_bg_opacity", self.hud_bg_opacity) or 0)))
        self.hud_stats_bg_opacity: int = max(0, min(90, int(self.app_state.get("hud_stats_bg_opacity", self.hud_bg_opacity) or 0)))
        self.hud_area_bg_opacity: int = max(0, min(90, int(self.app_state.get("hud_area_bg_opacity", self.hud_bg_opacity) or 0)))
        self.hud_show_area_checks: bool = bool(self.app_state.get("hud_show_area_checks", False))
        self.hud_flyout_current_area_only: bool = bool(self.app_state.get("hud_flyout_current_area_only", False))
        self.hud_sticky_bg_opacity: int = max(0, min(90, int(self.app_state.get("hud_sticky_bg_opacity", self.hud_bg_opacity) or 0)))
        self.hud_show_sticky_notes: bool = bool(self.app_state.get("hud_show_sticky_notes", False))
        self.hud_smithing_bg_opacity: int = max(0, min(90, int(self.app_state.get("hud_smithing_bg_opacity", self.hud_bg_opacity) or 0)))
        self.hud_show_smithing: bool = self.app_state.get("hud_show_smithing", True) is not False
        self.hud_smithing_vertical: bool = bool(self.app_state.get("hud_smithing_vertical", False))
        _sp = str(self.app_state.get("hud_stats_placement", "embedded") or "embedded")
        self.hud_stats_placement: str = _sp if _sp in ("embedded", "separate") else "embedded"
        _so = str(self.app_state.get("hud_stats_orientation", "vertical") or "vertical")
        self.hud_stats_orientation: str = _so if _so in ("vertical", "horizontal") else "vertical"
        _hs = str(self.app_state.get("hud_health_style", "hearts") or "hearts")
        self.hud_health_style: str = _hs if _hs in ("hearts", "bar") else "hearts"
        _dp = str(self.app_state.get("hud_dungeon_placement", "embedded") or "embedded")
        self.hud_dungeon_placement: str = _dp if _dp in ("embedded", "separate") else "embedded"
        _do = str(self.app_state.get("hud_dungeon_orientation", "vertical") or "vertical")
        self.hud_dungeon_orientation: str = _do if _do in ("vertical", "horizontal") else "vertical"
        self.hud_auto_launch_with_longshot: bool = self.app_state.get("hud_auto_launch_with_longshot", False) is True
        self.hud_scale: float = max(0.50, min(2.00, float(self.app_state.get("hud_scale", 1.0) or 1.0)))

        _tp = str(self.app_state.get("hud_theme_preset", "default") or "default").strip().lower()
        _def_pal = OVERLAY_THEME_PRESETS.get(_tp, OVERLAY_THEME_PRESETS["default"])
        self.hud_theme_bg_color: str = normalize_hud_hex_color(self.app_state.get("hud_theme_bg_color"), _def_pal[0])
        self.hud_theme_border_color: str = normalize_hud_hex_color(self.app_state.get("hud_theme_border_color"), _def_pal[1])
        self.hud_theme_accent_color: str = normalize_hud_hex_color(self.app_state.get("hud_theme_accent_color"), _def_pal[2])
        self.hud_theme_text_color: str = normalize_hud_hex_color(self.app_state.get("hud_theme_text_color"), _def_pal[3])
        if _tp in OVERLAY_THEME_PRESETS and (
            self.hud_theme_bg_color,
            self.hud_theme_border_color,
            self.hud_theme_accent_color,
            self.hud_theme_text_color,
        ) == OVERLAY_THEME_PRESETS[_tp]:
            self.hud_theme_preset: str = _tp
        elif _tp == "custom":
            self.hud_theme_preset = "custom"
        else:
            self.hud_theme_preset = detect_hud_theme_preset(
                self.hud_theme_bg_color,
                self.hud_theme_border_color,
                self.hud_theme_accent_color,
                self.hud_theme_text_color,
            )

        self.save_path: str = str(self.app_state.get("save_path") or "") if not self.auto_save else ""
        self.slot: str = str(self.app_state.get("slot") or "My game")
        self.extra_emulators: str = str(self.app_state.get("extra_emulators") or "")
        self.check_updates: bool = self.app_state.get("check_updates", True) is not False
        self.experimental_updates: bool = self.app_state.get("experimental_updates") is True
        self.skulltulas_always_present: bool = self.app_state.get("skulltulas_always_present") is True
        self.ap_address: str = str(self.app_state.get("ap_address") or "archipelago.gg:38281")

        self.qol_intro_skip: bool = self.app_state.get("qol_intro_skip", True) is not False
        self.qol_fast_chests: bool = self.app_state.get("qol_fast_chests", True) is not False
        self.qol_in_game_toasts: bool = self.app_state.get("qol_in_game_toasts", True) is not False
        self.in_game_toasts: bool = self.app_state.get("in_game_toasts", True) is not False
        self.toast_placement: str = normalize_toast_placement(self.app_state.get("toast_placement", "top_right"))
        self.toast_duration: float = normalize_toast_duration(
            self.app_state.get("toast_duration", DEFAULT_TOAST_DURATION)
        )
        self.full_options: Dict[str, Any] = dict(rando_options.defaults())
        self._pre_standalone_shuffles: Optional[Dict[str, Any]] = None

        self.artifact: Optional[Path] = None
        self.artifact_manifest: Optional[Dict[str, Any]] = None
        self.seed_name: str = ""
        self.party_context: Optional[Dict[str, Any]] = None
        self.regen_settings: Any = None
        self.tracker: Any = None
        self.tracker_counts: Optional[Dict[str, int]] = None
        self.current_checks: List[Dict[str, Any]] = []
        self.check_states: Dict[str, Dict[str, Any]] = {}

        self.connection_status: str = "Tracker not connected"
        self.turbo_enabled: bool = self.app_state.get("turbo_a", True) is not False
        self.turbo_status: str = ""

        self._apply_extra_emulators()
        self.auto_detect_missing_paths()
        if self.auto_save:
            self.follow_newest_save()

    @staticmethod
    def read_app_state() -> Dict[str, Any]:
        try:
            value = json.loads((STATE / "gui_state.json").read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def write_app_state(self, **values: Any) -> None:
        self.app_state.update(values)
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / "gui_state.json").write_text(
                json.dumps(self.app_state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _apply_extra_emulators(self) -> None:
        try:
            from oot_rando.tracker import live_memory
            live_memory.set_extra_emulators(self.extra_emulators.strip())
        except Exception:
            pass

    def auto_detect_missing_paths(self) -> None:
        changed = False
        try:
            if self.mods and not Path(self.mods).is_dir():
                info = pc_port.resolve_longshot_update(self.mods)
                rec = info.get("recommended") if isinstance(info, dict) else None
                if rec and rec.get("mods_dir") and Path(rec["mods_dir"]).is_dir():
                    self.mods = str(rec["mods_dir"])
                    changed = True

            if not self.mods or not Path(self.mods).is_dir():
                cand = _mods_dir_from_midna_config() or _default_eden_mods_dir()
                if cand and Path(cand).is_dir():
                    self.mods = pc_port.normalize_port_mods_dir(cand)
                    changed = True

            if self.mods and (not self.nup or not Path(self.nup).is_file()):
                cand_nup = _find_nup_near_mods(self.mods)
                if cand_nup and Path(cand_nup).is_file():
                    self.nup = cand_nup
                    changed = True
        except Exception:
            pass

        if changed:
            self.write_app_state(game_file=self.nup, mods_dir=self.mods)

    def adventure_name(self):
        """(name, hash) of the open adventure matching v0.8.5 Home & Sidebar."""
        rand_pat = re.compile(r"^[0-9a-f]{8,}$", re.IGNORECASE)
        if self.party_context:
            return (
                str(self.party_context.get("name") or ""),
                self.seed_name if rand_pat.fullmatch(self.seed_name or "") else "",
            )
        if not self.artifact:
            return "", ""
        if rand_pat.fullmatch(self.seed_name or ""):
            try:
                made = datetime.fromtimestamp((Path(self.artifact) / "manifest.json").stat().st_mtime)
                name = f"Game of {made.day} {made:%b}"
            except OSError:
                name = "Seed"
            return name, self.seed_name
        return self.seed_name, ""

    def hookshot_root(self) -> Optional[Path]:
        mods = Path(self.mods) if self.mods else None
        return mods.parent if mods and mods.name.lower() == "mods" else None

    def set_nup(self, value: str) -> None:
        value = value.strip()
        if value == self.nup:
            return
        self.nup = value
        self.write_app_state(game_file=self.nup)
        self.state_changed.emit()

    def set_mods(self, value: str) -> None:
        value = value.strip()
        if value:
            try:
                value = pc_port.normalize_port_mods_dir(value)
            except Exception:
                pass
        if value == self.mods:
            return
        self.mods = value
        self.write_app_state(mods_dir=self.mods)
        if not self.nup or not Path(self.nup).is_file():
            cand_nup = _find_nup_near_mods(self.mods)
            if cand_nup and Path(cand_nup).is_file():
                self.nup = cand_nup
                self.write_app_state(game_file=self.nup)
        if self.auto_save:
            self.follow_newest_save()
        self.mods_dir_changed.emit(self.mods)
        self.state_changed.emit()

    def set_save_path(self, value: str) -> None:
        value = value.strip()
        if value == self.save_path:
            return
        self.save_path = value
        self.write_app_state(save_path=self.save_path)
        self.state_changed.emit()

    def set_auto_save(self, enabled: bool) -> None:
        self.auto_save = bool(enabled)
        self.write_app_state(auto_save=self.auto_save)
        if self.auto_save:
            self.follow_newest_save()
        self.state_changed.emit()

    def set_show_unshuffled(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self.show_unshuffled:
            return
        self.show_unshuffled = val
        self.write_app_state(show_unshuffled=val)
        self.state_changed.emit()

    def set_slot(self, value: str) -> None:
        value = value.strip() or "My game"
        if value == self.slot:
            return
        self.slot = value
        self.write_app_state(slot=self.slot)
        self.state_changed.emit()

    def set_extra_emulators(self, value: str) -> None:
        text = value.strip()
        self.extra_emulators = text
        self._apply_extra_emulators()
        if text != (self.app_state.get("extra_emulators") or ""):
            self.write_app_state(extra_emulators=text)
        self.state_changed.emit()

    def set_experimental_updates(self, enabled: bool) -> None:
        self.experimental_updates = bool(enabled)
        self.write_app_state(experimental_updates=self.experimental_updates)

    HUD_SECTION_KEYS = (
        "upgrades",
        "fairy_rewards",
        "rewards",
        "songs",
        "keys",
        "souls",
        "rupees",
        "skulltulas",
        "hearts",
        "magic",
        "heart_pieces",
        "checks",
    )

    def hud_sections_dict(self) -> Dict[str, bool]:
        return {k: bool(getattr(self, f"hud_show_{k}", True)) for k in self.HUD_SECTION_KEYS}

    def set_hud_section(self, key: str, enabled: bool) -> None:
        if key not in self.HUD_SECTION_KEYS:
            return
        attr = f"hud_show_{key}"
        val = bool(enabled)
        if getattr(self, attr, True) == val:
            return
        setattr(self, attr, val)
        self.write_app_state(**{attr: val})
        self.hud_sections_changed.emit()

    def set_hud_theme(
        self,
        preset: Optional[str] = None,
        *,
        bg: Optional[str] = None,
        border: Optional[str] = None,
        accent: Optional[str] = None,
        text: Optional[str] = None,
    ) -> bool:
        cur_preset = str(getattr(self, "hud_theme_preset", "default") or "default").strip().lower()
        cur_bg = normalize_hud_hex_color(getattr(self, "hud_theme_bg_color", "#11161d"), "#11161d")
        cur_bd = normalize_hud_hex_color(getattr(self, "hud_theme_border_color", "#2b3748"), "#2b3748")
        cur_ac = normalize_hud_hex_color(getattr(self, "hud_theme_accent_color", "#4fd1c5"), "#4fd1c5")
        cur_tx = normalize_hud_hex_color(getattr(self, "hud_theme_text_color", "#f3f6fa"), "#f3f6fa")

        if preset is not None:
            p_clean = str(preset).strip().lower()
            if p_clean in OVERLAY_THEME_PRESETS and bg is None and border is None and accent is None and text is None:
                new_bg, new_bd, new_ac, new_tx = OVERLAY_THEME_PRESETS[p_clean]
                new_preset = p_clean
            else:
                pal = OVERLAY_THEME_PRESETS.get(p_clean, (cur_bg, cur_bd, cur_ac, cur_tx))
                new_bg = normalize_hud_hex_color(bg, pal[0]) if bg is not None else pal[0]
                new_bd = normalize_hud_hex_color(border, pal[1]) if border is not None else pal[1]
                new_ac = normalize_hud_hex_color(accent, pal[2]) if accent is not None else pal[2]
                new_tx = normalize_hud_hex_color(text, pal[3]) if text is not None else pal[3]
                if p_clean in OVERLAY_THEME_PRESETS and (new_bg, new_bd, new_ac, new_tx) == OVERLAY_THEME_PRESETS[p_clean]:
                    new_preset = p_clean
                elif p_clean == "custom":
                    new_preset = "custom"
                else:
                    new_preset = detect_hud_theme_preset(new_bg, new_bd, new_ac, new_tx)
        else:
            new_bg = normalize_hud_hex_color(bg, cur_bg) if bg is not None else cur_bg
            new_bd = normalize_hud_hex_color(border, cur_bd) if border is not None else cur_bd
            new_ac = normalize_hud_hex_color(accent, cur_ac) if accent is not None else cur_ac
            new_tx = normalize_hud_hex_color(text, cur_tx) if text is not None else cur_tx
            new_preset = detect_hud_theme_preset(new_bg, new_bd, new_ac, new_tx)

        if (new_preset, new_bg, new_bd, new_ac, new_tx) == (cur_preset, cur_bg, cur_bd, cur_ac, cur_tx):
            return False

        self.hud_theme_preset = new_preset
        self.hud_theme_bg_color = new_bg
        self.hud_theme_border_color = new_bd
        self.hud_theme_accent_color = new_ac
        self.hud_theme_text_color = new_tx
        self.write_app_state(
            hud_theme_preset=new_preset,
            hud_theme_bg_color=new_bg,
            hud_theme_border_color=new_bd,
            hud_theme_accent_color=new_ac,
            hud_theme_text_color=new_tx,
        )
        self.hud_sections_changed.emit()
        return True

    def set_hud_sections_bulk(
        self,
        sections: Dict[str, bool],
        bg_opacity: Optional[int] = None,
        dungeon_placement: Optional[str] = None,
        auto_launch_with_longshot: Optional[bool] = None,
        dungeon_orientation: Optional[str] = None,
        stats_placement: Optional[str] = None,
        sync_opacity: Optional[bool] = None,
        dungeon_bg_opacity: Optional[int] = None,
        stats_bg_opacity: Optional[int] = None,
        stats_orientation: Optional[str] = None,
        health_style: Optional[str] = None,
        show_area_checks: Optional[bool] = None,
        area_bg_opacity: Optional[int] = None,
        show_sticky_notes: Optional[bool] = None,
        sticky_bg_opacity: Optional[int] = None,
        show_smithing: Optional[bool] = None,
        smithing_bg_opacity: Optional[int] = None,
        smithing_vertical: Optional[bool] = None,
        flyout_current_area_only: Optional[bool] = None,
        theme_preset: Optional[str] = None,
        theme_bg_color: Optional[str] = None,
        theme_border_color: Optional[str] = None,
        theme_accent_color: Optional[str] = None,
        theme_text_color: Optional[str] = None,
        in_game_toasts: Optional[bool] = None,
        toast_placement: Optional[str] = None,
        toast_duration: Optional[float] = None,
    ) -> None:
        updates: Dict[str, Any] = {}
        for k in self.HUD_SECTION_KEYS:
            if k in sections:
                attr = f"hud_show_{k}"
                val = bool(sections[k])
                if getattr(self, attr, True) != val:
                    setattr(self, attr, val)
                    updates[attr] = val
        if bg_opacity is not None:
            op = max(0, min(90, int(bg_opacity)))
            if op != self.hud_bg_opacity:
                self.hud_bg_opacity = op
                updates["hud_bg_opacity"] = op
        if dungeon_placement in ("embedded", "separate") and dungeon_placement != self.hud_dungeon_placement:
            self.hud_dungeon_placement = dungeon_placement
            updates["hud_dungeon_placement"] = dungeon_placement
        if dungeon_orientation in ("vertical", "horizontal") and dungeon_orientation != self.hud_dungeon_orientation:
            self.hud_dungeon_orientation = dungeon_orientation
            updates["hud_dungeon_orientation"] = dungeon_orientation
        if auto_launch_with_longshot is not None:
            al = bool(auto_launch_with_longshot)
            if al != self.hud_auto_launch_with_longshot:
                self.hud_auto_launch_with_longshot = al
                updates["hud_auto_launch_with_longshot"] = al
        if stats_placement in ("embedded", "separate") and stats_placement != self.hud_stats_placement:
            self.hud_stats_placement = stats_placement
            updates["hud_stats_placement"] = stats_placement
        if stats_orientation in ("vertical", "horizontal") and stats_orientation != self.hud_stats_orientation:
            self.hud_stats_orientation = stats_orientation
            updates["hud_stats_orientation"] = stats_orientation
        if health_style in ("hearts", "bar") and health_style != self.hud_health_style:
            self.hud_health_style = health_style
            updates["hud_health_style"] = health_style
        if sync_opacity is not None:
            so = bool(sync_opacity)
            if so != self.hud_sync_opacity:
                self.hud_sync_opacity = so
                updates["hud_sync_opacity"] = so
        if dungeon_bg_opacity is not None:
            dop = max(0, min(90, int(dungeon_bg_opacity)))
            if dop != self.hud_dungeon_bg_opacity:
                self.hud_dungeon_bg_opacity = dop
                updates["hud_dungeon_bg_opacity"] = dop
        if stats_bg_opacity is not None:
            sop = max(0, min(90, int(stats_bg_opacity)))
            if sop != self.hud_stats_bg_opacity:
                self.hud_stats_bg_opacity = sop
                updates["hud_stats_bg_opacity"] = sop
        if show_area_checks is not None:
            sac = bool(show_area_checks)
            if sac != self.hud_show_area_checks:
                self.hud_show_area_checks = sac
                updates["hud_show_area_checks"] = sac
        if area_bg_opacity is not None:
            aop = max(0, min(90, int(area_bg_opacity)))
            if aop != self.hud_area_bg_opacity:
                self.hud_area_bg_opacity = aop
                updates["hud_area_bg_opacity"] = aop
        if show_sticky_notes is not None:
            ssn = bool(show_sticky_notes)
            if ssn != self.hud_show_sticky_notes:
                self.hud_show_sticky_notes = ssn
                updates["hud_show_sticky_notes"] = ssn
        if sticky_bg_opacity is not None:
            stop = max(0, min(90, int(sticky_bg_opacity)))
            if stop != self.hud_sticky_bg_opacity:
                self.hud_sticky_bg_opacity = stop
                updates["hud_sticky_bg_opacity"] = stop
        if show_smithing is not None:
            ssm = bool(show_smithing)
            if ssm != self.hud_show_smithing:
                self.hud_show_smithing = ssm
                updates["hud_show_smithing"] = ssm
        if smithing_bg_opacity is not None:
            smop = max(0, min(90, int(smithing_bg_opacity)))
            if smop != self.hud_smithing_bg_opacity:
                self.hud_smithing_bg_opacity = smop
                updates["hud_smithing_bg_opacity"] = smop
        if smithing_vertical is not None:
            smv = bool(smithing_vertical)
            if smv != self.hud_smithing_vertical:
                self.hud_smithing_vertical = smv
                updates["hud_smithing_vertical"] = smv
        if flyout_current_area_only is not None:
            fcao = bool(flyout_current_area_only)
            if fcao != self.hud_flyout_current_area_only:
                self.hud_flyout_current_area_only = fcao
                updates["hud_flyout_current_area_only"] = fcao
        if any(v is not None for v in (theme_preset, theme_bg_color, theme_border_color, theme_accent_color, theme_text_color)):
            new_bg = normalize_hud_hex_color(theme_bg_color, self.hud_theme_bg_color) if theme_bg_color is not None else self.hud_theme_bg_color
            new_bd = normalize_hud_hex_color(theme_border_color, self.hud_theme_border_color) if theme_border_color is not None else self.hud_theme_border_color
            new_ac = normalize_hud_hex_color(theme_accent_color, self.hud_theme_accent_color) if theme_accent_color is not None else self.hud_theme_accent_color
            new_tx = normalize_hud_hex_color(theme_text_color, self.hud_theme_text_color) if theme_text_color is not None else self.hud_theme_text_color
            p_raw = str(theme_preset or "").strip().lower()
            if p_raw in OVERLAY_THEME_PRESETS and (new_bg, new_bd, new_ac, new_tx) == OVERLAY_THEME_PRESETS[p_raw]:
                new_pr = p_raw
            elif p_raw == "custom":
                new_pr = "custom"
            else:
                new_pr = detect_hud_theme_preset(new_bg, new_bd, new_ac, new_tx)
            if (new_pr, new_bg, new_bd, new_ac, new_tx) != (
                self.hud_theme_preset,
                self.hud_theme_bg_color,
                self.hud_theme_border_color,
                self.hud_theme_accent_color,
                self.hud_theme_text_color,
            ):
                self.hud_theme_preset = new_pr
                self.hud_theme_bg_color = new_bg
                self.hud_theme_border_color = new_bd
                self.hud_theme_accent_color = new_ac
                self.hud_theme_text_color = new_tx
                updates["hud_theme_preset"] = new_pr
                updates["hud_theme_bg_color"] = new_bg
                updates["hud_theme_border_color"] = new_bd
                updates["hud_theme_accent_color"] = new_ac
                updates["hud_theme_text_color"] = new_tx
        if in_game_toasts is not None:
            igt = bool(in_game_toasts)
            if igt != self.in_game_toasts:
                self.in_game_toasts = igt
                updates["in_game_toasts"] = igt
        if toast_placement is not None:
            tpl = normalize_toast_placement(toast_placement)
            if tpl != self.toast_placement:
                self.toast_placement = tpl
                updates["toast_placement"] = tpl
        if toast_duration is not None:
            tdur = normalize_toast_duration(toast_duration)
            if tdur != self.toast_duration:
                self.toast_duration = tdur
                updates["toast_duration"] = tdur
        if updates:
            self.write_app_state(**updates)
            self.hud_sections_changed.emit()

    def set_hud_show_songs(self, enabled: bool) -> None:
        self.set_hud_section("songs", enabled)

    def set_hud_show_keys(self, enabled: bool) -> None:
        self.set_hud_section("keys", enabled)

    def set_hud_dungeon_placement(self, mode: str) -> None:
        val = mode if mode in ("embedded", "separate") else "embedded"
        if val == self.hud_dungeon_placement:
            return
        self.hud_dungeon_placement = val
        self.write_app_state(hud_dungeon_placement=val)
        self.hud_sections_changed.emit()

    def set_hud_dungeon_orientation(self, mode: str) -> None:
        val = mode if mode in ("vertical", "horizontal") else "vertical"
        if val == self.hud_dungeon_orientation:
            return
        self.hud_dungeon_orientation = val
        self.write_app_state(hud_dungeon_orientation=val)
        self.hud_sections_changed.emit()

    def set_hud_auto_launch_with_longshot(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self.hud_auto_launch_with_longshot:
            return
        self.hud_auto_launch_with_longshot = val
        self.write_app_state(hud_auto_launch_with_longshot=val)
        self.hud_sections_changed.emit()

    def set_hud_scale(self, scale: float) -> None:
        val = max(0.50, min(2.00, round(float(scale), 2)))
        if abs(val - self.hud_scale) < 0.001:
            return
        self.hud_scale = val
        self.write_app_state(hud_scale=val)
        self.hud_sections_changed.emit()

    def effective_hud_opacity(self, window_key: str = "main") -> int:
        if self.hud_sync_opacity or window_key == "main":
            return max(0, min(90, int(self.hud_bg_opacity)))
        if window_key == "dungeon":
            return max(0, min(90, int(self.hud_dungeon_bg_opacity)))
        if window_key == "stats":
            return max(0, min(90, int(self.hud_stats_bg_opacity)))
        if window_key == "area":
            return max(0, min(90, int(self.hud_area_bg_opacity)))
        if window_key == "sticky":
            return max(0, min(90, int(self.hud_sticky_bg_opacity)))
        if window_key == "smithing":
            return max(0, min(90, int(self.hud_smithing_bg_opacity)))
        return max(0, min(90, int(self.hud_bg_opacity)))

    def set_hud_sync_opacity(self, synced: bool) -> None:
        val = bool(synced)
        if val == self.hud_sync_opacity:
            return
        self.hud_sync_opacity = val
        updates: Dict[str, Any] = {"hud_sync_opacity": val}
        if val:
            self.hud_dungeon_bg_opacity = self.hud_bg_opacity
            self.hud_stats_bg_opacity = self.hud_bg_opacity
            updates["hud_dungeon_bg_opacity"] = self.hud_bg_opacity
            updates["hud_stats_bg_opacity"] = self.hud_bg_opacity
            self.hud_area_bg_opacity = self.hud_bg_opacity
            updates["hud_area_bg_opacity"] = self.hud_bg_opacity
            self.hud_sticky_bg_opacity = self.hud_bg_opacity
            updates["hud_sticky_bg_opacity"] = self.hud_bg_opacity
            self.hud_smithing_bg_opacity = self.hud_bg_opacity
            updates["hud_smithing_bg_opacity"] = self.hud_bg_opacity
        self.write_app_state(**updates)
        self.hud_sections_changed.emit()

    def set_hud_stats_orientation(self, mode: str) -> None:
        val = mode if mode in ("vertical", "horizontal") else "vertical"
        if val == self.hud_stats_orientation:
            return
        self.hud_stats_orientation = val
        self.write_app_state(hud_stats_orientation=val)
        self.hud_sections_changed.emit()

    def set_hud_health_style(self, style: str) -> None:
        val = style if style in ("hearts", "bar") else "hearts"
        if val == self.hud_health_style:
            return
        self.hud_health_style = val
        self.write_app_state(hud_health_style=val)
        self.hud_sections_changed.emit()

    def set_hud_stats_placement(self, mode: str) -> None:
        val = mode if mode in ("embedded", "separate") else "embedded"
        if val == self.hud_stats_placement:
            return
        self.hud_stats_placement = val
        self.write_app_state(hud_stats_placement=val)
        self.hud_sections_changed.emit()

    def set_hud_window_opacity(self, window_key: str, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        if self.hud_sync_opacity or window_key == "main":
            self.set_hud_bg_opacity(val)
            return
        if window_key == "dungeon":
            if val == self.hud_dungeon_bg_opacity:
                return
            self.hud_dungeon_bg_opacity = val
            self.write_app_state(hud_dungeon_bg_opacity=val)
            self.hud_sections_changed.emit()
        elif window_key == "stats":
            if val == self.hud_stats_bg_opacity:
                return
            self.hud_stats_bg_opacity = val
            self.write_app_state(hud_stats_bg_opacity=val)
            self.hud_sections_changed.emit()
        elif window_key == "area":
            if val == self.hud_area_bg_opacity:
                return
            self.hud_area_bg_opacity = val
            self.write_app_state(hud_area_bg_opacity=val)
            self.hud_sections_changed.emit()
        elif window_key == "sticky":
            if val == self.hud_sticky_bg_opacity:
                return
            self.hud_sticky_bg_opacity = val
            self.write_app_state(hud_sticky_bg_opacity=val)
            self.hud_sections_changed.emit()
        elif window_key == "smithing":
            if val == self.hud_smithing_bg_opacity:
                return
            self.hud_smithing_bg_opacity = val
            self.write_app_state(hud_smithing_bg_opacity=val)
            self.hud_sections_changed.emit()

    def set_hud_show_area_checks(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self.hud_show_area_checks:
            return
        self.hud_show_area_checks = val
        self.write_app_state(hud_show_area_checks=val)
        self.hud_sections_changed.emit()

    def set_hud_flyout_current_area_only(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self.hud_flyout_current_area_only:
            return
        self.hud_flyout_current_area_only = val
        self.write_app_state(hud_flyout_current_area_only=val)
        self.hud_sections_changed.emit()

    def set_hud_show_sticky_notes(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self.hud_show_sticky_notes:
            return
        self.hud_show_sticky_notes = val
        self.write_app_state(hud_show_sticky_notes=val)
        self.hud_sections_changed.emit()

    def set_hud_show_smithing(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self.hud_show_smithing:
            return
        self.hud_show_smithing = val
        self.write_app_state(hud_show_smithing=val)
        self.hud_sections_changed.emit()

    def set_hud_smithing_vertical(self, vertical: bool) -> None:
        val = bool(vertical)
        if val == self.hud_smithing_vertical:
            return
        self.hud_smithing_vertical = val
        self.write_app_state(hud_smithing_vertical=val)
        self.hud_sections_changed.emit()

    def _sync_companion_toasts(self) -> None:
        try:
            from oot_rando.longshot_v4 import ensure_companion_mod_staged, profile_dir_for_mods

            pdir = profile_dir_for_mods(self.mods_dir)
            if pdir is not None:
                seed_dir = self.active_seed_dir() if hasattr(self, "active_seed_dir") else None
                ensure_companion_mod_staged(
                    pdir,
                    seed_dir=seed_dir,
                    toasts_enabled=self.in_game_toasts,
                    toast_placement=self.toast_placement,
                    toast_duration=self.toast_duration,
                    notify_live=True,
                )
        except Exception:
            pass

    def set_in_game_toasts(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self.in_game_toasts:
            return
        self.in_game_toasts = val
        self.write_app_state(in_game_toasts=val)
        self._sync_companion_toasts()
        self.hud_sections_changed.emit()
        self.state_changed.emit()

    def set_toast_placement(self, placement: str) -> None:
        val = normalize_toast_placement(placement)
        if val == self.toast_placement:
            return
        self.toast_placement = val
        self.write_app_state(toast_placement=val)
        self._sync_companion_toasts()
        self.hud_sections_changed.emit()
        self.state_changed.emit()

    def set_toast_duration(self, duration: Any) -> None:
        val = normalize_toast_duration(duration)
        if val == self.toast_duration:
            return
        self.toast_duration = val
        self.write_app_state(toast_duration=val)
        self._sync_companion_toasts()
        self.hud_sections_changed.emit()
        self.state_changed.emit()

    def sticky_notes_file(self) -> Path:
        return STATE / "sticky_notes.json"

    def sticky_note_context(self) -> tuple[str, str]:
        if isinstance(self.party_context, dict):
            pid = str(self.party_context.get("id") or "").strip()
            pname = str(self.party_context.get("name") or "").strip()
            psaves = str(self.party_context.get("saves") or "").strip()
            if pid:
                return (f"party:{pid}", pname or pid)
            if psaves:
                return (f"party_saves:{psaves}", pname or Path(psaves).name)
        sp = str(self.save_path or "").strip()
        if sp:
            try:
                p = Path(sp)
                lbl = p.parent.name if p.name.lower() == "progress.sav" else p.stem
                return (f"save:{p}", lbl or p.name)
            except Exception:
                return (f"save:{sp}", sp)
        sn = str(self.seed_name or "").strip()
        if sn:
            return (f"seed:{sn}", sn)
        return ("default", "Default")

    def load_sticky_note(self, note_key: Optional[str] = None) -> str:
        key = str(note_key or self.sticky_note_context()[0])
        path = self.sticky_notes_file()
        if not path.is_file():
            return ""
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            notes = raw.get("notes") if isinstance(raw, dict) else None
            entry = notes.get(key) if isinstance(notes, dict) else None
            if isinstance(entry, dict):
                return str(entry.get("text") or "")
            if isinstance(entry, str):
                return entry
        except Exception:
            pass
        return ""

    def save_sticky_note(self, text: str, note_key: Optional[str] = None, label: Optional[str] = None) -> None:
        ctx_key, ctx_lbl = self.sticky_note_context()
        key = str(note_key or ctx_key)
        lbl = str(label if label is not None else ctx_lbl)
        path = self.sticky_notes_file()
        data: Dict[str, Any] = {"notes": {}}
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("notes"), dict):
                    data = raw
            except Exception:
                pass
        data.setdefault("notes", {})[key] = {"text": str(text or ""), "label": lbl}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def set_hud_bg_opacity(self, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        updates: Dict[str, Any] = {}
        if val != self.hud_bg_opacity:
            self.hud_bg_opacity = val
            updates["hud_bg_opacity"] = val
        if self.hud_sync_opacity:
            if val != self.hud_dungeon_bg_opacity:
                self.hud_dungeon_bg_opacity = val
                updates["hud_dungeon_bg_opacity"] = val
            if val != self.hud_stats_bg_opacity:
                self.hud_stats_bg_opacity = val
                updates["hud_stats_bg_opacity"] = val
            if val != self.hud_area_bg_opacity:
                self.hud_area_bg_opacity = val
                updates["hud_area_bg_opacity"] = val
            if val != self.hud_sticky_bg_opacity:
                self.hud_sticky_bg_opacity = val
                updates["hud_sticky_bg_opacity"] = val
            if val != self.hud_smithing_bg_opacity:
                self.hud_smithing_bg_opacity = val
                updates["hud_smithing_bg_opacity"] = val
        if not updates:
            return
        self.write_app_state(**updates)
        self.hud_sections_changed.emit()
        self.state_changed.emit()

    def _find_newest_save_path(self) -> Optional[Path]:
        if self.party_context and self.party_context.get("saves"):
            from oot_rando.gui.party_save_card import _load_tracking_metadata, _select_party_save
            saves = auto_tracker.resolve_party_save_root(
                self.party_context.get("saves"),
                self.party_context.get("mods"),
            )
            marker = None
            if self.artifact and Path(self.artifact).is_dir():
                _mp, meta = _load_tracking_metadata(Path(self.artifact))
                if isinstance(meta, dict):
                    marker = meta.get("seed_marker")
            picked, _stat, _snap = _select_party_save(saves, seed_marker=marker)
            if picked is None and marker is not None:
                picked, _stat, _snap = _select_party_save(saves, seed_marker=None)
            return picked
        return auto_tracker.newest_save(self.hookshot_root(), TITLE, self.mods or None)

    def follow_newest_save(self) -> bool:
        try:
            newest = self._find_newest_save_path()
            if newest is None:
                if self.party_context:
                    self.save_path = ""
                if not self.save_path:
                    self.connection_status = "No save found. Start a game and save, or choose progress.sav."
                return False
            if self.save_path and Path(self.save_path) == newest:
                return False
            self.save_path = str(newest)
            self.connection_status = "Most recent save: " + newest.parent.name + " — " + newest.parent.parent.name
            return True
        except Exception:
            return False

    def detect_save(self) -> Optional[Path]:
        self.auto_save = True
        self.write_app_state(auto_save=True)
        try:
            newest = self._find_newest_save_path()
            if newest is not None:
                self.save_path = str(newest)
                self.connection_status = "Most recent save: " + newest.parent.name + " — " + newest.parent.parent.name
                self.state_changed.emit()
                return newest
            self.connection_status = "No save found. Start a game and save, or choose progress.sav."
            self.state_changed.emit()
            return None
        except Exception as exc:
            self.connection_status = "Detection failed: " + str(exc)
            self.state_changed.emit()
            return None

    def set_turbo_enabled(self, enabled: bool) -> None:
        val = bool(enabled)
        if self.turbo_enabled == val:
            return
        self.turbo_enabled = val
        self.write_app_state(turbo_a=val)
        self.turbo_toggled.emit(val)
        self.state_changed.emit()

    def get_full_options(self) -> Dict[str, Any]:
        return dict(self.full_options)

    def set_full_options(self, values: Dict[str, Any], *, emit: bool = True) -> Dict[str, Any]:
        validated = dict(rando_options.validate(values))
        if validated == self.full_options:
            return dict(self.full_options)
        self.full_options = validated
        if emit:
            self.full_options_changed.emit(dict(self.full_options))
        return dict(self.full_options)

    def update_forging_options(self, **updates: Any) -> Dict[str, Any]:
        merged = dict(self.full_options)
        merged.update(updates)
        return self.set_full_options(merged)

    def set_forging_standalone(self) -> Dict[str, Any]:
        overrides = rando_options.standalone_forging_overrides()
        if not rando_options.is_standalone_forging(self.full_options):
            self._pre_standalone_shuffles = {
                k: self.full_options[k]
                for k in overrides
                if k != "multi_piece_forging" and k in self.full_options
            }
        merged = dict(self.full_options)
        merged.update(overrides)
        return self.set_full_options(merged)

    def set_forging_integrated(self) -> Dict[str, Any]:
        merged = dict(self.full_options)
        merged["multi_piece_forging"] = True
        if not merged.get("shuffle_chests", True):
            if self._pre_standalone_shuffles:
                merged.update(self._pre_standalone_shuffles)
            if not merged.get("shuffle_chests", True):
                merged["shuffle_chests"] = True
        return self.set_full_options(merged)


def discover_parties_root(saved_root: str = "") -> Path:
    """Locate the active Parties library: saved path -> local app_dir/Parties -> sibling repo Parties with library.json."""
    from oot_rando.paths import app_dir

    if saved_root:
        p = Path(saved_root)
        if p.is_dir() and (p / "library.json").is_file():
            return p

    local = app_dir() / "Parties"
    if local.is_dir() and any(local.glob("*/party.json")):
        return local

    candidates = []
    app_root = app_dir()
    parent = app_root.parent
    search_parents = [parent]
    if parent.name == "dist":
        search_parents.extend([parent.parent, parent.parent.parent])
    seen_dirs = set()
    for base in search_parents:
        if not base.is_dir():
            continue
        check_cands = [base / "Parties"]
        try:
            for sib in base.iterdir():
                if not sib.is_dir() or sib.name.startswith(".") or sib == app_root:
                    continue
                check_cands.append(sib / "Parties")
        except OSError:
            pass
        for cand in check_cands:
            try:
                resolved = cand.resolve()
            except OSError:
                resolved = cand
            if resolved in seen_dirs:
                continue
            seen_dirs.add(resolved)
            lib_json = cand / "library.json"
            if lib_json.is_file() and any(cand.glob("*/party.json")):
                try:
                    mt = lib_json.stat().st_mtime
                except OSError:
                    mt = 0.0
                candidates.append((mt, cand))

    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    return local


def find_installed_seed_dir(mods_dir: str) -> Optional[Path]:
    """Detect an active randomizer seed installed directly in mods_dir (including Midna Thin Overlay & Merged_Zelda_Rando)."""
    if not mods_dir:
        return None
    mpath = Path(mods_dir)
    if not mpath.is_dir():
        return None
    from oot_rando.longshot_v4 import (
        MIDNA_COMPAT_OVERLAY_FOLDER,
        MIDNA_OVERLAY_MANIFEST_FILENAME,
        profile_dir_for_mods,
        read_profile_json,
    )
    from oot_rando.randomizer.artifact import is_randomizer_seed

    overlay_manifest = mpath / MIDNA_COMPAT_OVERLAY_FOLDER / MIDNA_OVERLAY_MANIFEST_FILENAME
    if overlay_manifest.is_file():
        try:
            ov = json.loads(overlay_manifest.read_text(encoding="utf-8"))
            rpath = Path(str(ov.get("rando_path") or ""))
            if rpath.is_dir() and is_randomizer_seed(rpath):
                return rpath
        except Exception:
            pass

    disabled_rel_paths: set[str] = set()
    prof = profile_dir_for_mods(mpath)
    if prof is not None and (prof / "profile.json").is_file():
        try:
            pdoc = read_profile_json(prof)
            for ent in pdoc.get("mods") or []:
                if isinstance(ent, dict) and ent.get("on") is False and isinstance(ent.get("path"), str):
                    disabled_rel_paths.add(ent["path"].replace("\\", "/"))
        except Exception:
            pass

    seeds = []
    try:
        for entry in mpath.iterdir():
            if not entry.is_dir():
                continue
            if entry.name.startswith(".") or entry.name.endswith((".building", ".staging", ".tmp", ".bak", ".old")):
                continue
            if f"mods/{entry.name}" in disabled_rel_paths:
                continue
            if is_randomizer_seed(entry) or (entry.name == "Merged_Zelda_Rando" and (entry / "manifest.json").is_file()):
                try:
                    mt = (entry / "manifest.json").stat().st_mtime
                except OSError:
                    mt = 0.0
                seeds.append((mt, entry))
    except OSError:
        pass
    if seeds:
        seeds.sort(key=lambda item: item[0], reverse=True)
        return seeds[0][1]
    merged = mpath / "Merged_Zelda_Rando"
    if (merged / "manifest.json").is_file() and "mods/Merged_Zelda_Rando" not in disabled_rel_paths:
        return merged
    return None
