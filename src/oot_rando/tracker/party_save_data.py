"""Compact OoT file-select style save summary card with real game item icons."""
from collections import Counter
import json
from pathlib import Path

from oot_rando.tracker import game_overlay
from oot_rando.formats.save_file import load_snapshot

_SAVE_SUMMARY_CACHE = {}

STONES = [
    ("Kokiri Emerald", "KE", "#3fb950", "#1f6f31"),
    ("Goron Ruby", "GR", "#d9434e", "#821f27"),
    ("Zora Sapphire", "ZS", "#3b86e0", "#1c4d8c"),
]

# Clockwise starting at top (12 o-clock) to match the OoT medallion ring
MEDALLIONS = [
    ("Light Medallion", "Li", "#d9c241", "#8c7a1a"),
    ("Forest Medallion", "Fo", "#44b54d", "#226b28"),
    ("Fire Medallion", "Fi", "#d65238", "#822918"),
    ("Water Medallion", "Wa", "#3b80d9", "#1d4b8a"),
    ("Spirit Medallion", "Sp", "#de9331", "#8c5712"),
    ("Shadow Medallion", "Sh", "#8e55c9", "#52287d"),
]

SONGS_TOP = [
    ("Zeldas Lullaby", "ZL", "#d8c448"),
    ("Eponas Song", "Ep", "#d67b38"),
    ("Sarias Song", "Sa", "#46b34f"),
    ("Suns Song", "Su", "#e0a938"),
    ("Song of Time", "SoT", "#5ca8d6"),
    ("Song of Storms", "SoS", "#8e9aa6"),
]

SONGS_WARP = [
    ("Minuet of Forest", "Min", "#46b34f"),
    ("Bolero of Fire", "Bol", "#d45538"),
    ("Serenade of Water", "Ser", "#3b7ed6"),
    ("Requiem of Spirit", "Req", "#d99436"),
    ("Nocturne of Shadow", "Noc", "#8c56c4"),
    ("Prelude of Light", "Pre", "#d8c448"),
]

SONGS_EXTRA = [
    ("Scarecrows Song", "Sc", "#9a9588"),
]

_STONE_TOKEN_MAP = {
    "Item_Stone_Forest": "Kokiri Emerald",
    "Item_Stone_Fire": "Goron Ruby",
    "Item_Stone_Water": "Zora Sapphire",
}

_MEDALLION_TOKEN_MAP = {
    "Item_Medal_Forest": "Forest Medallion",
    "Item_Medal_Fire": "Fire Medallion",
    "Item_Medal_Water": "Water Medallion",
    "Item_Medal_Spirit": "Spirit Medallion",
    "Item_Medal_Shadow": "Shadow Medallion",
    "Item_Medal_Light": "Light Medallion",
    "Item_Medallion_Forest": "Forest Medallion",
    "Item_Medallion_Fire": "Fire Medallion",
    "Item_Medallion_Water": "Water Medallion",
    "Item_Medallion_Spirit": "Spirit Medallion",
    "Item_Medallion_Shadow": "Shadow Medallion",
    "Item_Medallion_Light": "Light Medallion",
}

_SONG_TOKEN_MAP = {
    "Song_Lullaby": "Zeldas Lullaby",
    "Song_Epona": "Eponas Song",
    "Song_Saria": "Sarias Song",
    "Song_Sun": "Suns Song",
    "Song_Time": "Song of Time",
    "Song_Storms": "Song of Storms",
    "Song_Minuet": "Minuet of Forest",
    "Song_Bolero": "Bolero of Fire",
    "Song_Serenade": "Serenade of Water",
    "Song_Requiem": "Requiem of Spirit",
    "Song_Nocturne": "Nocturne of Shadow",
    "Song_Prelude": "Prelude of Light",
    "Song_Scarecrow": "Scarecrows Song",
    "Item_Melody_Lullaby": "Zeldas Lullaby",
    "Item_Melody_ZeldaLullaby": "Zeldas Lullaby",
    "Item_Melody_EponaSong": "Eponas Song",
    "Item_Melody_SariaSong": "Sarias Song",
    "Item_Melody_SunSong": "Suns Song",
    "Item_Melody_TimeSong": "Song of Time",
    "Item_Melody_StormSong": "Song of Storms",
    "Item_Melody_ForestMinuet": "Minuet of Forest",
    "Item_Melody_FireBolero": "Bolero of Fire",
    "Item_Melody_WaterSerenade": "Serenade of Water",
    "Item_Melody_SpiritRequiem": "Requiem of Spirit",
    "Item_Melody_ShadowNocturne": "Nocturne of Shadow",
    "Item_Melody_LightPrelude": "Prelude of Light",
    "Item_Melody_ScarecrowSong": "Scarecrows Song",
}

_SONG_ICON_TOKENS = {
    "Zeldas Lullaby": "Song_Lullaby",
    "Eponas Song": "Song_Epona",
    "Sarias Song": "Song_Saria",
    "Suns Song": "Song_Sun",
    "Song of Time": "Song_Time",
    "Song of Storms": "Song_Storms",
    "Minuet of Forest": "Song_Minuet",
    "Bolero of Fire": "Song_Bolero",
    "Serenade of Water": "Song_Serenade",
    "Requiem of Spirit": "Song_Requiem",
    "Nocturne of Shadow": "Song_Nocturne",
    "Prelude of Light": "Song_Prelude",
    "Scarecrows Song": "Song_Scarecrow",
    "Scarecrow Song": "Song_Scarecrow",
}


# GameData String64/32/16 hashes with SaveFileIndex == -1 (transient runtime RAM:
# Shop_SelectItemName, UI_MessageTargetActorName, Scrub_Business_TempItemName_00..03,
# PlayerWeaponBeforeForceEquipMasterSword, etc.) or SaveFileIndex == 2 (system).
# Never treat these transient strings as owned inventory items — e.g. hovering a shop
# ware or triggering a Fake Item Trap UI message briefly writes an actor name here.
TRANSIENT_STRING_HASHES = frozenset(
    {
        0x0B570AB2,
        0x0D196685,
        0x123AF204,
        0x3AD1FD51,
        0x4CE38750,
        0x58E02405,
        0x5DB4B3E2,
        0x5F670179,
        0x6000F875,
        0x63BB68B9,
        0x6815384F,
        0x724542DE,
        0x7620EAF1,
        0x9824206C,
        0x9F368CA1,
        0xA242CCC2,
        0xA2D53B0D,
        0xB1C65019,
        0xCAD3FFE5,
        0xD7B68707,
        0xDBB9ED91,
        0xEE27BF71,
        0xFA895B31,
        0xFDF0879E,
        0x0CCCC6CD,
        0xF74E0E8E,
    }
)


def _apply_string_snapshot_items(snapshot, counts):
    strings_map = snapshot.get("strings") if isinstance(snapshot, dict) else None
    if not isinstance(strings_map, dict) or not strings_map:
        return
    present = set()
    for h, v in strings_map.items():
        if not v:
            continue
        try:
            if int(h) in TRANSIENT_STRING_HASHES:
                continue
        except (TypeError, ValueError):
            pass
        sv = str(v)
        low_sv = sv.lower()
        if (
            "Item_Trap_" in sv
            or sv.startswith(("Trap:", "RandoTrap"))
            or "ice trap" in low_sv
            or low_sv.startswith(("trap:", "fake item", "fake "))
        ):
            continue
        present.add(sv)
    if not present:
        return

    token_to_item = {}
    for item_name, tokens in getattr(game_overlay, "ICONS", {}).items():
        for idx, tok in enumerate(tokens, start=1):
            token_to_item.setdefault(tok, []).append((item_name, idx))

    for tok in present:
        for item_name, lvl in token_to_item.get(tok, ()):
            counts[item_name] = max(int(counts.get(item_name, 0)), lvl)
        if tok in _STONE_TOKEN_MAP:
            s_name = _STONE_TOKEN_MAP[tok]
            counts[s_name] = max(int(counts.get(s_name, 0)), 1)
        if tok in _MEDALLION_TOKEN_MAP:
            m_name = _MEDALLION_TOKEN_MAP[tok]
            counts[m_name] = max(int(counts.get(m_name, 0)), 1)
        if tok in _SONG_TOKEN_MAP:
            sg_name = _SONG_TOKEN_MAP[tok]
            counts[sg_name] = max(int(counts.get(sg_name, 0)), 1)


def _list_party_saves(saves_dir):
    root = Path(saves_dir)
    search_roots = []
    if root.name == "saves":
        for sub in ("save-work", "save"):
            cand = root / sub
            if cand.is_dir():
                search_roots.append(cand)
        if not search_roots and root.is_dir():
            search_roots.append(root)
    elif root.name == "save":
        if (root.parent / "save-work").is_dir():
            search_roots.append(root.parent / "save-work")
        if root.is_dir():
            search_roots.append(root)
    elif root.name == "save-work":
        if root.is_dir():
            search_roots.append(root)
        if (root.parent / "save").is_dir():
            search_roots.append(root.parent / "save")
    elif root.is_dir():
        search_roots.append(root)
    if not search_roots:
        return []
    found = []
    seen = set()
    for sroot in search_roots:
        for sav in sroot.rglob("progress.sav"):
            if "modstore" in sav.parts:
                continue
            try:
                rp = str(sav.resolve())
                if rp in seen:
                    continue
                seen.add(rp)
                st = sav.stat()
            except OSError:
                continue
            found.append((st.st_mtime_ns, st.st_size, sav))
    found.sort(key=lambda item: item[0], reverse=True)
    return found


def _sibling_save_mtime_ns(sav):
    """When Longshot bulk-copies save/ -> save-work/ on launch, use sibling save/ mtime to break ties."""
    parts = list(sav.parts)
    if "save-work" not in parts:
        try:
            return sav.stat().st_mtime_ns
        except OSError:
            return 0
    idx = parts.index("save-work")
    parts[idx] = "save"
    sib = Path(*parts)
    try:
        return sib.stat().st_mtime_ns if sib.is_file() else 0
    except OSError:
        return 0


def _snapshot_progress_score(snap):
    if not isinstance(snap, dict):
        return (0, 0)
    b_true = sum(1 for v in (snap.get("bool") or {}).values() if v is True)
    b64_true = len(snap.get("bool64") or ())
    nz_int = sum(1 for v in (snap.get("int") or {}).values() if v)
    return (b_true + b64_true, nz_int)


def _select_party_save(saves_dir, seed_marker=None):
    """Pick the newest save matching seed_marker, breaking save-work bulk-copy ties by sibling mtime & progress."""
    candidates = _list_party_saves(saves_dir)
    if not candidates:
        return None, None, None

    marker_int = None
    if seed_marker is not None:
        try:
            marker_int = int(seed_marker)
        except (TypeError, ValueError):
            marker_int = None

    raw_matched = []
    newest_mt = None
    burst_ns = 250_000_000  # 250ms: Longshot startup bulk-copy window; newer live save-work always wins by mt_ns
    for mt_ns, sz, sav in candidates:
        if newest_mt is not None and abs(newest_mt - mt_ns) >= burst_ns:
            break
        snap = None
        if marker_int is not None:
            try:
                snap = load_snapshot(sav)
            except Exception:
                continue
            if not (isinstance(snap, dict) and snap.get("bool", {}).get(marker_int) is True):
                continue
        if newest_mt is None:
            newest_mt = mt_ns
        raw_matched.append((mt_ns, sav, sz, snap))

    if not raw_matched:
        return None, None, None
    if len(raw_matched) == 1:
        mt_ns, sav, sz, snap = raw_matched[0]
        return sav, (mt_ns, sz), snap

    tied = [row for row in raw_matched if abs(newest_mt - row[0]) < burst_ns]
    if len(tied) == 1:
        mt_ns, sav, sz, snap = tied[0]
        return sav, (mt_ns, sz), snap

    ranked = []
    for mt_ns, sav, sz, snap in tied:
        if snap is None:
            try:
                snap = load_snapshot(sav)
            except Exception:
                snap = None
        sib_mt = _sibling_save_mtime_ns(sav)
        prog = _snapshot_progress_score(snap)
        ranked.append((sib_mt, prog, mt_ns, sav.parent.name, sav, sz, snap))

    ranked.sort(key=lambda r: (r[0], r[1], r[2], r[3]), reverse=True)
    _sib, _prog, mt_ns, _slot, sav, sz, snap = ranked[0]
    return sav, (mt_ns, sz), snap


_UNSHUFFLED_CACHE = {}


def unshuffled_check_ids(seed_dir):
    """Ids of ``checks.json`` rows left vanilla (``randomized: false``), cached by mtime."""
    cpath = Path(seed_dir) / "checks.json"
    try:
        mtime = cpath.stat().st_mtime_ns
    except OSError:
        return frozenset()
    key = str(cpath)
    hit = _UNSHUFFLED_CACHE.get(key)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    try:
        rows = json.loads(cpath.read_text(encoding="utf-8")).get("checks") or []
    except Exception:
        rows = []
    ids = frozenset(
        str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("id") and r.get("randomized") is False
    )
    if len(_UNSHUFFLED_CACHE) > 64:
        _UNSHUFFLED_CACHE.clear()
    _UNSHUFFLED_CACHE[key] = (mtime, ids)
    return ids


def _tracked_check_total(metadata):
    rows = (metadata or {}).get("checks") if isinstance(metadata, dict) else None
    if not isinstance(rows, dict):
        return 0
    uns = (metadata.get("_unshuffled") or ()) if isinstance(metadata, dict) else ()
    return sum(
        1 for g, r in rows.items()
        if g not in uns and not (isinstance(r, dict) and r.get("randomized") is False)
    )


def _load_tracking_metadata(seed_path):
    """Prefer tracking.json (full inventory/check flags/seed_marker), falling back to checks.json."""
    seed_p = Path(seed_path)
    uns = unshuffled_check_ids(seed_p)
    for fname in ("tracking.json", "checks.json"):
        meta_path = seed_p / fname
        if not meta_path.is_file():
            continue
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            meta = raw.get("tracker") if isinstance(raw.get("tracker"), dict) else raw
            if isinstance(meta, dict):
                if uns and isinstance(meta.get("checks"), dict):
                    meta = dict(meta)
                    meta["_unshuffled"] = uns
                return meta, meta_path
        except Exception:
            continue
    return {}, seed_p / "tracking.json"


def _build_row_cells(row, counts, known, tracked, *, skip_bottle=False):
    line = []
    for item, abbr, label, levels, colour in row:
        if skip_bottle and item == "Bottle":
            continue
        level = int(counts.get(item, 0))
        eff_label = label
        eff_icon = game_overlay.icon_name(item, level)
        if item == "Zeldas Letter" and int(counts.get("Zeldas Letter", 0)) == 0 and int(counts.get("Rutos Letter", 0)) > 0:
            level = 1
            eff_label = "Ruto's Letter"
            eff_icon = game_overlay.icon_name("Rutos Letter", 1)
        state = "owned" if level else ("missing" if (item in tracked and item in known) else "unknown")
        line.append({
            "item": item,
            "abbr": abbr,
            "label": eff_label,
            "level": level,
            "levels": levels,
            "colour": colour,
            "state": state,
            "icon": eff_icon,
        })
    return line


def _build_grid_and_badges(counts, known, tracked):
    items_grid = [_build_row_cells(row, counts, known, tracked, skip_bottle=True) for row in game_overlay.GRID[:2]]
    upgrades = _build_row_cells(game_overlay.GRID[2], counts, known, tracked) if len(game_overlay.GRID) > 2 else []
    fairy_rewards = _build_row_cells(game_overlay.GRID[3], counts, known, tracked) if len(game_overlay.GRID) > 3 else []

    stones = [
        {"item": it, "abbr": ab, "colour": col, "border": brd, "owned": bool(counts.get(it, 0)), "icon": game_overlay.icon_name(it, 1)}
        for it, ab, col, brd in STONES
    ]
    medallions = [
        {"item": it, "abbr": ab, "colour": col, "border": brd, "owned": bool(counts.get(it, 0)), "icon": game_overlay.icon_name(it, 1)}
        for it, ab, col, brd in MEDALLIONS
    ]

    def _song_owned(name):
        if counts.get(name, 0):
            return True
        alt = name.replace("s ", chr(39) + "s ")
        if counts.get(alt, 0):
            return True
        if name == "Scarecrows Song":
            return bool(counts.get("Scarecrow Song", 0) or counts.get("Scarecrow" + chr(39) + "s Song", 0))
        return False

    songs_top = [{"item": it, "abbr": ab, "colour": col, "owned": _song_owned(it)} for it, ab, col in SONGS_TOP]
    songs_warp = [{"item": it, "abbr": ab, "colour": col, "owned": _song_owned(it)} for it, ab, col in SONGS_WARP]
    songs_extra = [{"item": it, "abbr": ab, "colour": col, "owned": _song_owned(it)} for it, ab, col in SONGS_EXTRA]
    return items_grid, upgrades, fairy_rewards, stones, medallions, songs_top, songs_warp, songs_extra


def _compute_dungeon_items(metadata, manifest, snapshot):
    from oot_rando.tracker.dungeon_items import dungeon_items
    mf = manifest if isinstance(manifest, dict) else {}
    settings_block = mf.get("settings")
    ap_block = mf.get("archipelago")
    opts = {}
    for candidate in (
        mf.get("options"),
        settings_block.get("full") if isinstance(settings_block, dict) else None,
        ap_block.get("options") if isinstance(ap_block, dict) else None,
    ):
        if isinstance(candidate, dict):
            for k, v in candidate.items():
                opts.setdefault(k, v)
    if isinstance(settings_block, dict):
        for k, v in settings_block.items():
            if k != "full" and not isinstance(v, dict):
                opts.setdefault(k, v)
    logic_cfg = (metadata or {}).get("logic") or {}
    for k, v in (logic_cfg.get("settings") or {}).items():
        opts.setdefault(k, v)
    obs = Counter()
    if isinstance(snapshot, dict) and isinstance(metadata, dict):
        from oot_rando.tracker.auto_tracker import TrackerSession
        for row in (metadata.get("checks") or {}).values():
            ref = row.get("collection") if isinstance(row, dict) else None
            if ref and row.get("item") and TrackerSession._collected(ref, snapshot, metadata) is True:
                obs[row["item"]] += 1
    return dungeon_items((metadata or {}).get("keys"), snapshot, options=opts, observed_checks=obs)


def _empty_summary(total, tracked, dungeon_items=None):
    items_grid, upgrades, fairy_rewards, stones, medallions, songs_top, songs_warp, songs_extra = _build_grid_and_badges(Counter(), set(), tracked)
    bottles = [
        {"slot": f"B{i + 1}", "owned": False, "icon": game_overlay.icon_name("Bottle", 1)}
        for i in range(5)
    ]
    return {
        "started": False,
        "slot": "New File",
        "hearts": 3,
        "skulltulas": 0,
        "rupees": 0,
        "done": 0,
        "total": total,
        "stones": stones,
        "medallions": medallions,
        "items": items_grid,
        "upgrades": upgrades,
        "fairy_rewards": fairy_rewards,
        "bottles": bottles,
        "songs_top": songs_top,
        "songs_warp": songs_warp,
        "songs_extra": songs_extra,
        "dungeon_items": [dict(r) for r in (dungeon_items or ())],
    }

def clear_save_summary_cache():
    """Clear cached save-card summaries so modified/newly created saves re-render immediately."""
    _SAVE_SUMMARY_CACHE.clear()
    _UNSHUFFLED_CACHE.clear()


def _load_seed_manifest(seed_path):
    mf_path = Path(seed_path) / "manifest.json"
    if not mf_path.is_file():
        return {}, mf_path
    try:
        raw = json.loads(mf_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw, mf_path
    except Exception:
        pass
    return {}, mf_path


def summarize_party_save(seed_dir, saves_dir):
    """Return an OoT file-select summary dict for a party seed + save folder."""
    seed_path = Path(seed_dir)
    metadata, meta_path = _load_tracking_metadata(seed_path)
    manifest, mf_path = _load_seed_manifest(seed_path)
    total = _tracked_check_total(metadata)
    tracked = {r.get("item") for r in metadata.get("inventory", []) if isinstance(r, dict) and r.get("item")}
    seed_marker = metadata.get("seed_marker")

    sav, stat_pair, preloaded_snap = _select_party_save(saves_dir, seed_marker=seed_marker)
    if sav is None or stat_pair is None:
        return _empty_summary(total, tracked, dungeon_items=_compute_dungeon_items(metadata, manifest, None))

    mt_ns, sz = stat_pair
    try:
        meta_mtime = meta_path.stat().st_mtime_ns if meta_path.is_file() else 0
    except OSError:
        meta_mtime = 0
    try:
        mf_mtime = mf_path.stat().st_mtime_ns if mf_path.is_file() else 0
    except OSError:
        mf_mtime = 0

    cache_key = (str(sav), mt_ns, sz, str(meta_path), meta_mtime, mf_mtime)
    cached = _SAVE_SUMMARY_CACHE.get(cache_key)
    if cached is not None:
        return cached

    if preloaded_snap is not None:
        snapshot = preloaded_snap
    else:
        try:
            snapshot = load_snapshot(sav)
        except Exception:
            return _empty_summary(total, tracked, dungeon_items=_compute_dungeon_items(metadata, manifest, None))

    from oot_rando.tracker.auto_tracker import resolve_snapshot_inventory
    counts, known, done = resolve_snapshot_inventory(
        snapshot,
        metadata,
        manifest,
        tracked_items=tracked,
    )
    dungeons = _compute_dungeon_items(metadata, manifest, snapshot)
    result = build_party_summary_from_counts(
        counts,
        known,
        tracked,
        done=done,
        total=total,
        slot=sav.parent.name,
        saved_mtime_ns=mt_ns,
        started=True,
        base_save_mtime_ns=mt_ns,
        live_active=False,
        dungeon_items=dungeons,
    )
    if len(_SAVE_SUMMARY_CACHE) > 64:
        _SAVE_SUMMARY_CACHE.clear()
    _SAVE_SUMMARY_CACHE[cache_key] = result
    return result


CARD_SNAPSHOT_FILENAME = "card_snapshot.json"


def build_party_summary_from_counts(
    counts,
    known,
    tracked,
    *,
    done: int,
    total: int,
    slot: str = "slot_00",
    saved_mtime_ns: int = 0,
    started: bool = True,
    base_save_mtime_ns: int = 0,
    live_active: bool = False,
    dungeon_items=None,
) -> dict:
    norm_counts = Counter(counts or {})
    echo_gem_lvl = max(int(norm_counts.get("Echo Gem", 0)), int(norm_counts.get("Stone of Agony", 0)))
    if echo_gem_lvl:
        norm_counts["Stone of Agony"] = max(int(norm_counts.get("Stone of Agony", 0)), echo_gem_lvl)
    goggles_lvl = max(int(norm_counts.get("Goggles of Truth", 0)), int(norm_counts.get("Lens of Truth", 0)))
    if goggles_lvl:
        norm_counts["Lens of Truth"] = max(int(norm_counts.get("Lens of Truth", 0)), goggles_lvl)
    bottle_count = max(0, min(5, int(norm_counts.get("Bottle", 0) or 0)))
    norm_counts["Bottle"] = bottle_count
    bottles = [
        {"slot": f"B{i + 1}", "owned": bottle_count > i, "icon": game_overlay.icon_name("Bottle", 1)}
        for i in range(5)
    ]
    calc_hearts = 3 + int(norm_counts.get("Heart Container", 0)) + (int(norm_counts.get("Piece of Heart", 0)) // 4)
    hearts = max(calc_hearts, int(norm_counts.get("Hearts", 0) or 0))
    skulltulas = int(norm_counts.get("Gold Skulltula Token", 0) or 0)
    rupees = int(norm_counts.get("Rupees", norm_counts.get("Rupee", 0)) or 0)
    items_grid, upgrades, fairy_rewards, stones, medallions, songs_top, songs_warp, songs_extra = _build_grid_and_badges(norm_counts, known or set(), tracked or set())
    str_lvl = int(norm_counts.get("Progressive Strength Upgrade", 0))
    scl_lvl = int(norm_counts.get("Progressive Scale", 0))
    z_letter_lvl = 1 if int(norm_counts.get("Zeldas Letter", 0)) > 0 else 0
    r_letter_lvl = 1 if int(norm_counts.get("Rutos Letter", 0)) > 0 else 0
    letter_lvl = 1 if (z_letter_lvl or r_letter_lvl) else 0
    letter_item = "Rutos Letter" if (z_letter_lvl == 0 and r_letter_lvl > 0) else "Zeldas Letter"
    quest_items = [
        {
            "label": "Strength",
            "level": str_lvl,
            "max": 3,
            "colour": "#5f84b0",
            "icon": game_overlay.icon_name("Progressive Strength Upgrade", max(1, str_lvl)),
        },
        {
            "label": "Scale",
            "level": scl_lvl,
            "max": 2,
            "colour": "#5f84b0",
            "icon": game_overlay.icon_name("Progressive Scale", max(1, scl_lvl)),
        },
        {
            "label": "Letter",
            "level": letter_lvl,
            "max": 1,
            "colour": "#a9814a",
            "icon": game_overlay.icon_name(letter_item, 1),
        },
    ]
    from oot_rando.longshot_v4 import describe_save_slot
    slot_str = str(slot or "slot_00")
    slot_meta = describe_save_slot(slot_str)
    return {
        "started": bool(started),
        "saved_mtime_ns": int(saved_mtime_ns or 0),
        "base_save_mtime_ns": int(base_save_mtime_ns or saved_mtime_ns or 0),
        "live_active": bool(live_active),
        "slot": slot_str,
        "slot_label": slot_meta["label"],
        "file_number": slot_meta["file_number"],
        "quest": slot_meta["quest"],
        "is_master_quest": slot_meta["is_master_quest"],
        "hearts": hearts,
        "skulltulas": skulltulas,
        "rupees": rupees,
        "done": int(done),
        "total": int(total),
        "stones": stones,
        "medallions": medallions,
        "items": items_grid,
        "upgrades": upgrades,
        "fairy_rewards": fairy_rewards,
        "bottles": bottles,
        "quest_items": quest_items,
        "songs_top": songs_top,
        "songs_warp": songs_warp,
        "songs_extra": songs_extra,
        "dungeon_items": [dict(r) for r in (dungeon_items or ())],
    }


def save_party_card_snapshot(tracker_dir: Path, seed_id: str, summary: dict) -> None:
    if not tracker_dir or not isinstance(summary, dict) or not summary.get("started"):
        return
    import os, time
    clean = dict(summary)
    clean["live_active"] = False
    if not clean.get("saved_mtime_ns"):
        clean["saved_mtime_ns"] = time.time_ns()
    payload = {
        "schema": 1,
        "seed_id": str(seed_id or ""),
        "captured_ns": time.time_ns(),
        "summary": clean,
    }
    try:
        td = Path(tracker_dir)
        td.mkdir(parents=True, exist_ok=True)
        tmp = td / (CARD_SNAPSHOT_FILENAME + ".tmp")
        dst = td / CARD_SNAPSHOT_FILENAME
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, dst)
    except OSError:
        pass


def load_party_card_snapshot(tracker_dir: Path, seed_id: str = ""):
    if not tracker_dir:
        return None
    p = Path(tracker_dir) / CARD_SNAPSHOT_FILENAME
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if seed_id and data.get("seed_id") and str(data.get("seed_id")) != str(seed_id):
        return None
    summ = data.get("summary")
    if isinstance(summ, dict) and summ.get("started"):
        return summ
    return None


def reconcile_party_card_summary(disk_summary, snap_summary):
    def _backfill_dungeons(chosen, fallback):
        if isinstance(chosen, dict) and isinstance(fallback, dict) and not chosen.get("dungeon_items") and fallback.get("dungeon_items"):
            out = dict(chosen)
            out["dungeon_items"] = list(fallback["dungeon_items"])
            return out
        return chosen

    if not isinstance(snap_summary, dict) or not snap_summary.get("started"):
        return disk_summary
    if not isinstance(disk_summary, dict) or not disk_summary.get("started"):
        return _backfill_dungeons(dict(snap_summary), disk_summary)
    disk_mt = int(disk_summary.get("saved_mtime_ns") or 0)
    snap_base_mt = int(snap_summary.get("base_save_mtime_ns") or 0)
    if disk_mt > 0 and snap_base_mt > 0 and disk_mt > snap_base_mt:
        return disk_summary
    if disk_mt == snap_base_mt:
        return _backfill_dungeons(dict(snap_summary), disk_summary)
    return disk_summary


