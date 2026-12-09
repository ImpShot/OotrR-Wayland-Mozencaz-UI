# Persistent named seed generation loadouts with schema-safe coercion and optional Midna mod loadout pairing.
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from oot_rando.logic import rando_options
from oot_rando.paths import state_dir

SCHEMA_VERSION = 1
MAX_LOADOUT_NAME_LEN = 80


def loadouts_file_path(custom_state_dir: Optional[Path | str] = None) -> Path:
    if custom_state_dir is None:
        return state_dir() / "seed_loadouts.json"
    p = Path(custom_state_dir)
    return p if p.suffix.lower() == ".json" else (p / "seed_loadouts.json")


def _migrate_misnamed_loadout_dir(target: Path) -> Path:
    """If ``target`` accidentally exists as a directory named ``*.json`` containing ``seed_loadouts.json``,
    migrate the inner JSON file up to ``target`` cleanly."""
    if not target.is_dir():
        return target
    inner = target / "seed_loadouts.json"
    inner_bytes: Optional[bytes] = None
    if inner.is_file():
        try:
            inner_bytes = inner.read_bytes()
        except OSError:
            return inner
    try:
        shutil.rmtree(target)
        if inner_bytes is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(inner_bytes)
        return target
    except OSError:
        return inner if inner.is_file() else target


def extract_ap_yaml_open_forest(text: str) -> Optional[bool]:
    """Extract ``open_forest`` from the ``OoT Remake`` section of an Archipelago YAML, or ``None``."""
    try:
        import yaml
        document = yaml.safe_load(text)
    except Exception:
        return None
    if not isinstance(document, dict):
        return None
    original = document.get("Ocarina of Time") or document.get("oot")
    remake = document.get(rando_options.AP_GAME)
    if not (
        isinstance(remake, dict)
        and (document.get("game") == rando_options.AP_GAME or not isinstance(original, dict))
    ):
        return None
    extra = document.get(rando_options.AP_APP_SECTION)
    if isinstance(extra, dict) and "open_forest" in extra:
        raw: Any = extra["open_forest"]
    elif "open_forest" in remake:
        raw = remake["open_forest"]
    else:
        return None
    if isinstance(raw, dict):
        weighted = [
            (k, w)
            for k, w in raw.items()
            if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0
        ]
        if len(weighted) != 1:
            return None
        raw = weighted[0][0]
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        return bool(raw)
    low_of = str(raw).strip().lower()
    if low_of in ("true", "on", "1", "yes", "open"):
        return True
    if low_of in ("false", "off", "0", "no", "closed", "closed_deku"):
        return False
    return None


def _clean_name(name: str) -> str:
    cleaned = str(name or "").strip()
    if not cleaned or len(cleaned) > MAX_LOADOUT_NAME_LEN:
        raise ValueError(f"Loadout name must be 1–{MAX_LOADOUT_NAME_LEN} characters.")
    return cleaned


def coerce_full_options(raw_full: Any) -> Tuple[Dict[str, Any], List[str]]:
    # Safely coerce stored JSON option values into current rando_options schema without failing on stale keys.
    notes: List[str] = []
    result = rando_options.defaults()
    if not isinstance(raw_full, dict):
        return rando_options.validate(result), notes

    raw_data = dict(raw_full)
    for switch, count_key in (("big_poe_first_random", "big_poe_first_count"), ("big_poe_random", "big_poe_count")):
        if raw_data.pop(switch, False) is True:
            raw_data[count_key] = "random"
    raw_data.pop("open_forest", None)

    for key, raw_val in raw_data.items():
        if key not in rando_options.BY_NAME:
            notes.append(f"Ignored obsolete/unknown option: {key}")
            continue
        opt = rando_options.BY_NAME[key]
        if opt.kind == "list":
            if isinstance(raw_val, (list, tuple)):
                allowed_set = set(opt.allowed())
                kept = tuple(v for v in opt.allowed() if v in raw_val and v in allowed_set)
                result[key] = kept
            else:
                notes.append(f"Reset {key} to default (invalid list)")
        elif opt.kind == "items":
            kept_items: Dict[str, int] = {}
            if isinstance(raw_val, dict):
                for item_name, cnt in raw_val.items():
                    if item_name in rando_options.STARTABLE_ITEMS and isinstance(cnt, int) and not isinstance(cnt, bool):
                        clamped_cnt = max(1, min(rando_options.MAX_START_COUNT, cnt))
                        kept_items[item_name] = clamped_cnt
                    else:
                        notes.append(f"Skipped unsupported starting item: {item_name}")
            result[key] = dict(sorted(kept_items.items()))
        elif opt.kind == "bool":
            if isinstance(raw_val, bool):
                if opt.supported(raw_val):
                    result[key] = raw_val
                else:
                    notes.append(f"Reset unsupported {key}={raw_val!r}")
            else:
                notes.append(f"Reset non-boolean {key}")
        elif opt.kind == "int":
            allows_random = bool(
                getattr(opt, "random", False)
                or getattr(opt, "allows_random", False)
                or "random" in getattr(opt, "choices", ())
                or "random" in opt.allowed()
            )
            named_vals = tuple(getattr(opt, "named", ()) or ())
            if isinstance(raw_val, str) and raw_val.strip().lower() in ("random", "randomized") and allows_random:
                if opt.supported("random"):
                    result[key] = "random"
                else:
                    notes.append(f"Reset unsupported {key}={raw_val!r}")
            elif isinstance(raw_val, str) and raw_val.strip().lower() in named_vals:
                matched_named = raw_val.strip().lower()
                if opt.supported(matched_named):
                    result[key] = matched_named
                else:
                    notes.append(f"Reset unsupported {key}={raw_val!r}")
            elif isinstance(raw_val, int) and not isinstance(raw_val, bool):
                min_v = max(1, int(opt.minimum)) if key == "chicken_count" else int(opt.minimum)
                clamped = max(min_v, min(int(opt.maximum), raw_val))
                if opt.supported(clamped):
                    result[key] = clamped
                else:
                    notes.append(f"Reset unsupported integer {key}={raw_val}")
            else:
                notes.append(f"Reset non-integer {key}")
        else:
            cand_val = (
                "random"
                if isinstance(raw_val, str)
                and raw_val.strip().lower() in ("random", "randomized")
                and ("random" in getattr(opt, "choices", ()) or "random" in opt.allowed())
                else raw_val
            )
            if cand_val in opt.allowed() and opt.supported(cand_val):
                result[key] = cand_val
            else:
                notes.append(f"Reset unsupported choice {key}={raw_val!r}")

    if result.get("starting_age") == "adult":
        result["open_door_of_time"] = True

    moved_keys = result.get("shuffle_smallkeys") not in ("vanilla", "remove")
    if moved_keys and result.get("key_rings") == "off":
        result["key_rings"] = "all"
        notes.append("Enabled All Dungeons key rings required by shuffled small keys")
    elif (not moved_keys) and result.get("key_rings") != "off":
        result["key_rings"] = "off"
        notes.append("Turned off key rings because small keys are Vanilla/Removed")
    if result.get("key_rings") == "choose" and not result.get("key_rings_list"):
        result["key_rings"] = "all"
        notes.append("Switched empty Chosen Dungeons key rings to All Dungeons")

    if type(result.get("big_poe_count")) is int and type(result.get("big_poe_first_count")) is int:
        if "big_poe_first_count" not in raw_data:
            result["big_poe_count"] = max(2, result["big_poe_count"])
            result["big_poe_first_count"] = max(1, min(result["big_poe_first_count"], result["big_poe_count"] - 1))
        elif "big_poe_count" not in raw_data and result["big_poe_count"] <= result["big_poe_first_count"]:
            result["big_poe_count"] = min(10, result["big_poe_first_count"] + 1)
        elif result["big_poe_count"] <= result["big_poe_first_count"]:
            result["big_poe_first_count"] = max(1, result["big_poe_count"] - 1)
            notes.append("Clamped big_poe_first_count below big_poe_count")

    if (
        type(result.get("trials")) is int
        and type(result.get("medallion_locked_trials")) is int
        and "medallion_locked_trials" not in raw_data
    ):
        result["medallion_locked_trials"] = min(result["medallion_locked_trials"], result["trials"])

    return rando_options.validate(result, supported_only=True), notes


def serialize_full_for_json(full_values: Dict[str, Any]) -> Dict[str, Any]:
    validated = rando_options.validate(full_values)
    out: Dict[str, Any] = {}
    for k, v in validated.items():
        if isinstance(v, tuple):
            out[k] = list(v)
        elif isinstance(v, dict):
            out[k] = dict(sorted(v.items()))
        else:
            out[k] = v
    return out


class SeedLoadoutStore:
    def __init__(self, custom_state_dir: Optional[Path | str] = None) -> None:
        self._state_dir = Path(custom_state_dir) if custom_state_dir is not None else None

    @property
    def path(self) -> Path:
        return loadouts_file_path(self._state_dir)

    def _read_doc(self) -> Dict[str, Any]:
        p = _migrate_misnamed_loadout_dir(self.path)
        if not p.is_file():
            return {"schema_version": SCHEMA_VERSION, "active": "", "loadouts": {}}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {"schema_version": SCHEMA_VERSION, "active": "", "loadouts": {}}
            loadouts = raw.get("loadouts")
            clean_map = {str(k): dict(v) for k, v in loadouts.items() if isinstance(v, dict)} if isinstance(loadouts, dict) else {}
            active = str(raw.get("active") or "")
            if active not in clean_map:
                active = ""
            return {"schema_version": SCHEMA_VERSION, "active": active, "loadouts": clean_map}
        except (OSError, ValueError):
            return {"schema_version": SCHEMA_VERSION, "active": "", "loadouts": {}}

    def _write_doc(self, doc: Dict[str, Any]) -> None:
        p = _migrate_misnamed_loadout_dir(self.path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "active": str(doc.get("active") or ""),
            "loadouts": dict(doc.get("loadouts") or {}),
        }
        fd, tmp_name = tempfile.mkstemp(prefix=".seed_loadouts_", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, str(p))
        except Exception:
            try:
                if os.path.exists(tmp_name):
                    os.remove(tmp_name)
            except OSError:
                pass
            raise

    def list_loadouts(self) -> Dict[str, Dict[str, Any]]:
        return dict(self._read_doc()["loadouts"])

    def active_name(self) -> str:
        return str(self._read_doc()["active"])

    def set_active_name(self, name: str) -> None:
        doc = self._read_doc()
        clean = str(name or "").strip()
        doc["active"] = clean if clean in doc["loadouts"] else ""
        self._write_doc(doc)

    def get_loadout(self, name: str) -> Optional[Dict[str, Any]]:
        return self.list_loadouts().get(str(name or "").strip())

    def save_loadout(
        self,
        name: str,
        *,
        open_forest: bool,
        skulltulas_always_present: bool,
        skip_locked_cutscenes: bool,
        skip_auto_dialogues: bool,
        skip_chest_cutscenes: bool,
        full_values: Dict[str, Any],
        auto_skip_cutscenes: bool = False,
        in_game_toasts: bool = True,
        economy_preset: str = "vanilla",
        linked_mod_loadout: Optional[str] = None,
    ) -> Dict[str, Any]:
        key = _clean_name(name)
        doc = self._read_doc()
        prev = doc["loadouts"].get(key) or {}
        if linked_mod_loadout is None:
            mod_link = str(prev.get("linked_mod_loadout") or "")
        else:
            mod_link = str(linked_mod_loadout or "").strip()

        entry = {
            "open_forest": bool(open_forest),
            "skulltulas_always_present": bool(skulltulas_always_present),
            "skip_locked_cutscenes": bool(skip_locked_cutscenes),
            "skip_auto_dialogues": bool(skip_auto_dialogues),
            "skip_chest_cutscenes": bool(skip_chest_cutscenes),
            "auto_skip_cutscenes": bool(auto_skip_cutscenes),
            "in_game_toasts": bool(in_game_toasts),
            "economy_preset": str(economy_preset or "vanilla"),
            "full": serialize_full_for_json(full_values),
            "linked_mod_loadout": mod_link,
            "updated": datetime.now(timezone.utc).isoformat(),
        }
        doc["loadouts"][key] = entry
        doc["active"] = key
        self._write_doc(doc)
        return entry

    def set_linked_mod_loadout(self, seed_loadout_name: str, mod_loadout_name: str) -> bool:
        key = str(seed_loadout_name or "").strip()
        doc = self._read_doc()
        if key not in doc["loadouts"]:
            return False
        doc["loadouts"][key]["linked_mod_loadout"] = str(mod_loadout_name or "").strip()
        self._write_doc(doc)
        return True

    def rename_loadout(self, old_name: str, new_name: str) -> None:
        old_k = str(old_name or "").strip()
        new_k = _clean_name(new_name)
        doc = self._read_doc()
        if old_k not in doc["loadouts"]:
            raise KeyError("Seed loadout not found: " + old_k)
        if old_k == new_k:
            return
        doc["loadouts"][new_k] = doc["loadouts"].pop(old_k)
        if doc.get("active") == old_k:
            doc["active"] = new_k
        self._write_doc(doc)

    def duplicate_loadout(self, source_name: str, new_name: str) -> Dict[str, Any]:
        src_k = str(source_name or "").strip()
        new_k = _clean_name(new_name)
        doc = self._read_doc()
        if src_k not in doc["loadouts"]:
            raise KeyError("Seed loadout not found: " + src_k)
        copied = json.loads(json.dumps(doc["loadouts"][src_k]))
        copied["updated"] = datetime.now(timezone.utc).isoformat()
        doc["loadouts"][new_k] = copied
        doc["active"] = new_k
        self._write_doc(doc)
        return copied

    def delete_loadout(self, name: str) -> bool:
        key = str(name or "").strip()
        doc = self._read_doc()
        if key not in doc["loadouts"]:
            return False
        del doc["loadouts"][key]
        if doc.get("active") == key:
            doc["active"] = ""
        self._write_doc(doc)
        return True

    def resolve_loadout_payload(self, name: str) -> Optional[Tuple[Dict[str, Any], List[str]]]:
        raw = self.get_loadout(name)
        if raw is None:
            return None
        coerced_full, notes = coerce_full_options(raw.get("full"))
        payload = {
            "open_forest": raw.get("open_forest", True) is not False,
            "skulltulas_always_present": raw.get("skulltulas_always_present", False) is True,
            "skip_locked_cutscenes": raw.get("skip_locked_cutscenes", True) is not False,
            "skip_auto_dialogues": raw.get("skip_auto_dialogues", True) is not False,
            "skip_chest_cutscenes": raw.get("skip_chest_cutscenes", True) is not False,
            "auto_skip_cutscenes": bool(
                raw.get("auto_skip_cutscenes") is True
                or coerced_full.get("auto_skip_cutscenes") is True
            ),
            "in_game_toasts": raw.get("in_game_toasts", True) is not False,
            "economy_preset": str(raw.get("economy_preset") or "vanilla"),
            "full": coerced_full,
            "linked_mod_loadout": str(raw.get("linked_mod_loadout") or "").strip(),
        }
        return payload, notes


def apply_midna_preset_headless_or_live(mod_preset_name: str, midna_window: Any = None) -> bool:
    # Apply a paired Midna mod loadout either through the mounted Midna window or directly via AppConfig.
    target = str(mod_preset_name or "").strip()
    if not target:
        return False
    if midna_window is not None and hasattr(midna_window, "_apply_loadout_preset"):
        if target in midna_window.cfg.list_presets():
            midna_window._apply_loadout_preset(target)
            return True
        return False
    try:
        from oot_rando.midnas_devotion.core.config import AppConfig
        cfg = AppConfig()
        preset = cfg.get_preset(target)
        if not preset:
            return False
        updates = {
            "active_preset_name": target,
            "selected_char_path": preset.get("selected_char_path"),
            "prefer_rando_logo": bool(preset.get("prefer_rando_logo", True)),
            "enabled_standalone": list(preset.get("enabled_standalone") or []),
            "mod_order": list(preset.get("mod_order") or []),
        }
        cfg.save_settings(updates)
        linked_out = str(preset.get("linked_out_preset") or "").strip()
        if linked_out and cfg.get_out_folder_preset(linked_out):
            cfg.apply_out_folder_preset(linked_out)
        return True
    except Exception:
        return False


def list_available_midna_presets(midna_window: Any = None) -> List[str]:
    try:
        if midna_window is not None and hasattr(midna_window, "cfg"):
            return sorted(midna_window.cfg.list_presets().keys(), key=str.casefold)
        from oot_rando.midnas_devotion.core.config import AppConfig
        return sorted(AppConfig().list_presets().keys(), key=str.casefold)
    except Exception:
        return []
