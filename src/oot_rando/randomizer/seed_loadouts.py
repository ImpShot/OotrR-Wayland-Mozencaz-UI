"""Local named seed presets, compatible with the dev Seed Loadouts JSON file."""
from dataclasses import fields
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Tuple

from oot_rando.logic import rando_options
from oot_rando.patching.item_replacements import ECONOMY_PRESETS
from oot_rando.paths import state_dir
from oot_rando.randomizer.randomizer_core import Settings


SCHEMA_VERSION = 1
MAX_LOADOUT_NAME_LEN = 80
PRESET_FIELDS = frozenset(f.name for f in fields(Settings)) - {'seed', 'archipelago'}
# Dev used these defaults when reading a loadout that predated a skip setting.
LEGACY_SKIPS = {'skip_locked_cutscenes': True, 'skip_auto_dialogues': True, 'skip_chest_cutscenes': True}


def coerce_full_options(raw_full: Any) -> Tuple[Dict[str, Any], List[str]]:
    # Safely coerce stored JSON option values into current rando_options schema without failing on stale keys.
    notes: List[str] = []
    result = rando_options.defaults()
    if not isinstance(raw_full, dict):
        return rando_options.validate(result), notes

    raw_data = rando_options.from_legacy(raw_full)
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
                kept = tuple(v for v in opt.allowed() if v in raw_val)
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



class SeedLoadoutStore:
    """Read and atomically update named preset rows without dropping foreign metadata."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else state_dir() / 'seed_loadouts.json'
        # Old dev installations could place the file inside a same-named
        # directory. Use it in place; never remove a directory to migrate it.
        if self.path.is_dir():
            self.path /= 'seed_loadouts.json'

    def read(self):
        try:
            doc = json.loads(self.path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            return {'schema_version': SCHEMA_VERSION, 'active': '', 'loadouts': {}}
        if (not isinstance(doc, dict) or doc.get('schema_version', SCHEMA_VERSION) != SCHEMA_VERSION
                or not isinstance(doc.get('loadouts'), dict)
                or any(not isinstance(value, dict) for value in doc['loadouts'].values())):
            raise ValueError('Unsupported seed presets file; existing data was not changed.')
        if not isinstance(doc.get('active'), str) or doc['active'] not in doc['loadouts']:
            doc['active'] = ''
        return doc

    def _write(self, doc):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, scratch = tempfile.mkstemp(prefix='.seed_loadouts_', suffix='.tmp', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(doc, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(scratch, self.path)
        finally:
            Path(scratch).unlink(missing_ok=True)

    def save(self, name, settings, *, overwrite=False):
        name = name.strip()
        if not 1 <= len(name) <= MAX_LOADOUT_NAME_LEN:
            raise ValueError(f'Preset name must be 1–{MAX_LOADOUT_NAME_LEN} characters.')
        settings.validate()
        doc = self.read()
        if name in doc['loadouts'] and not overwrite:
            raise ValueError('A preset already has this name. Select it and use Update to overwrite it.')
        if overwrite and name not in doc['loadouts']:
            raise ValueError('This preset no longer exists.')
        previous = doc['loadouts'].get(name, {})
        entry = dict(previous, **{key: getattr(settings, key) for key in sorted(PRESET_FIELDS)})
        # Preserve unknown dev-only options when saving back into a shared file.
        old_full = previous.get('full')
        if settings.full is not None and isinstance(old_full, dict):
            entry['full'] = {**{k: v for k, v in old_full.items() if k not in rando_options.BY_NAME},
                             **settings.full}
        entry['updated'] = datetime.now(timezone.utc).isoformat()
        doc['loadouts'][name] = entry
        doc['active'] = name
        self._write(doc)
        return name

    def load(self, name, seed):
        raw = self.read()['loadouts'][name]
        entry = {key: raw[key] for key in PRESET_FIELDS if key in raw}
        notes = []
        if isinstance(entry.get('full'), dict):
            entry.setdefault('randomize_chests', False)
            for key, default in LEGACY_SKIPS.items():
                entry.setdefault(key, default)
            entry['full'], notes = coerce_full_options(entry['full'])
        if entry.get('economy_preset', 'vanilla') not in ECONOMY_PRESETS:
            notes.append('Reset unsupported Rupee Mania preset')
            entry['economy_preset'] = 'vanilla'
        # An empty seed field can still load a preset. Validation should check
        # the settings, not require the player to choose their seed name first.
        settings = Settings(seed='Settings preset', **entry).validate()
        settings.seed = seed
        return settings, notes

    def select(self, name):
        doc = self.read()
        if name and name not in doc['loadouts']:
            raise KeyError(name)
        if name != doc['active']:
            doc['active'] = name
            self._write(doc)

    def delete(self, name):
        doc = self.read()
        del doc['loadouts'][name]
        if doc['active'] == name:
            doc['active'] = ''
        self._write(doc)
