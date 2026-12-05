"""Runtime logic rule upgrader & group cardinality deduplicator for TrackerSession & overlays.

Upgrades pre-0.12.28 whole-dungeon ``logic == 'area'`` checks, maps ``logic == 'junk'``
playable checks whose vanilla ``Drop__CheckActor`` left ``KNOWN_CHEST_LOCATIONS`` skipped,
pins multi-member ``logic == 'group'`` rules 1-to-1 (both directly by check label and via
bijection elimination), and computes cardinality-capped group bounds so partially open
groups never inflate ``Now`` / ``Overall`` area check counts.
"""
from __future__ import annotations

from collections import defaultdict
import re
from typing import Any

from oot_rando.game.extra_sources import (
    AFTER_GANONDORF,
    AREA_REGIONS,
    COW_SPOTS,
    KNOWN_SOURCE_LOCATIONS,
    LABEL_LOCATIONS,
    LABEL_RULES,
    N64_POT_NAMES,
    TIER3_EXACT_GUARDS,
)
from oot_rando.game.remake_world import (
    CHEST_RULE_EVENTS,
    KNOWN_CHEST_LOCATIONS,
    REMAKE_ONLY_CHESTS,
)
from oot_rando.logic.rules import split_age_member

PREFIX_EXPANSIONS: tuple[tuple[str, str], ...] = (
    ("FiT ", "Fire Temple "),
    ("FoT ", "Forest Temple "),
    ("WT ", "Water Temple "),
    ("SpT ", "Spirit Temple "),
    ("ShT ", "Shadow Temple "),
    ("Shadow ", "Shadow Temple "),
    ("DT ", "Deku Tree "),
    ("DC ", "Dodongos Cavern "),
    ("Jabu ", "Jabu Jabus Belly "),
    ("Well ", "Bottom of the Well "),
    ("BotW ", "Bottom of the Well "),
    ("IC ", "Ice Cavern "),
    ("GTG ", "Gerudo Training Ground "),
    ("IGC ", "Ganons Castle "),
    ("Ganon's Castle ", "Ganons Castle "),
    ("Fortress ", "GF "),
    ("KaK ", "Kak "),
)

EXACT_GROUP_LABEL_ALIASES: dict[str, str] = {
    "fit big lava room north chest": "Fire Temple Big Lava Room Lower Open Door Chest",
    "fit flame maze right chest": "Fire Temple Boulder Maze Lower Chest",
    "dmt outside goron city bombable wall chest": "DMT Chest",
    "well gs likelike room": "Bottom of the Well GS Like Like Cage",
    "zr gs hidden cave": "ZF GS Hidden Cave",
    "zr near domain poh": "ZR Near Domain Freestanding PoH",
    "zr near raised grottos poh": "ZR Near Open Grotto Freestanding PoH",
    "spt gs child side metal fence": "Spirit Temple GS Metal Fence",
    "spt gs hall after child sun block room": "Spirit Temple GS Hall After Sun Block Room",
    "spt child sun block room chest": "Spirit Temple Sun Block Room Chest",
}


def _norm_label(text: str) -> str:
    cleaned = re.sub(r"\s*\((?:child|adult)\)\s*$", "", str(text or "").strip(), flags=re.IGNORECASE)
    cleaned = cleaned.replace("'", "")
    return re.sub(r"\s+", " ", cleaned).strip().casefold()


def _candidate_norm_labels(cname: str) -> set[str]:
    nl = _norm_label(cname)
    if not nl:
        return set()
    cands = {nl}
    # Strip trailing replica index when multiple remake chests map to one AP room name (e.g. 'FiT Scarecrow Chest 1..3')
    stripped_num = re.sub(r"\s+\d+$", "", nl)
    if stripped_num and stripped_num != nl:
        cands.add(stripped_num)
    if nl in EXACT_GROUP_LABEL_ALIASES:
        cands.add(_norm_label(EXACT_GROUP_LABEL_ALIASES[nl]))
    for pfx, exp in PREFIX_EXPANSIONS:
        if cname.startswith(pfx):
            expanded = _norm_label(exp + cname[len(pfx) :])
            cands.add(expanded)
            exp_no_num = re.sub(r"\s+\d+$", "", expanded)
            if exp_no_num and exp_no_num != expanded:
                cands.add(exp_no_num)
    return cands


def upgrade_tracker_logic(
    checks_list: list[dict[str, Any]] | None,
    metadata: dict[str, Any] | None,
    logic: Any,
) -> dict[str, int]:
    """Upgrade ``metadata['checks']`` and ``logic.virtual`` in-memory without touching disk files."""
    stats = {"area_upgraded": 0, "junk_upgraded": 0, "group_pinned": 0, "group_narrowed": 0}
    if not isinstance(metadata, dict) or logic is None or getattr(logic, "data", None) is None:
        return stats
    raw_checks = metadata.get("checks")
    if not isinstance(raw_checks, dict) or not raw_checks:
        return stats

    by_id: dict[str, dict[str, Any]] = {}
    for c in checks_list or ():
        if isinstance(c, dict) and c.get("id"):
            by_id[str(c["id"])] = c

    virt: dict[str, list[str]] = {k: list(v) for k, v in (getattr(logic, "virtual", None) or {}).items()}
    checks_meta: dict[str, Any] = {
        k: dict(v) if isinstance(v, dict) else v for k, v in raw_checks.items()
    }
    loc_regions = getattr(logic, "location_region", None) or {}
    regions = getattr(logic, "regions", None) or {}

    # Pass 1: Upgrade legacy 'area' checks and unmapped playable 'junk' checks
    for cid, row in checks_meta.items():
        if not isinstance(row, dict):
            continue
        if cid.startswith("DreamWorld#") or (cid in AFTER_GANONDORF and cid.startswith("GanonCastle#")):
            continue
        lmode = row.get("logic")
        if lmode not in ("area", "junk"):
            continue

        chk = by_id.get(cid) or {}
        cname = str(chk.get("name") or chk.get("label") or "")
        age_sfx = ""
        low_cname = cname.rstrip().lower()
        if low_cname.endswith("(child)"):
            age_sfx = "Child|"
        elif low_cname.endswith("(adult)"):
            age_sfx = "Adult|"
        clean_lbl = re.sub(r"\s*\((?:child|adult)\)\s*$", "", cname, flags=re.IGNORECASE).strip()
        folder = cid.split("#", 1)[0] if "#" in cid else ""
        vkey = str(row.get("location") or f"Remake|{cid}")

        new_members: list[str] | None = None
        new_mode = "exact"

        if cid in KNOWN_CHEST_LOCATIONS and KNOWN_CHEST_LOCATIONS[cid] in loc_regions:
            new_members = [KNOWN_CHEST_LOCATIONS[cid]]
        elif cid in REMAKE_ONLY_CHESTS and cid in CHEST_RULE_EVENTS:
            new_members = ["Souls|" + CHEST_RULE_EVENTS[cid]]
            new_mode = "group"
        elif cid in KNOWN_SOURCE_LOCATIONS and KNOWN_SOURCE_LOCATIONS[cid] in loc_regions:
            new_members = [KNOWN_SOURCE_LOCATIONS[cid]]
        elif cid in TIER3_EXACT_GUARDS:
            t3_mems = [
                (age_sfx + m if (age_sfx and not m.startswith("Souls|")) else m)
                for m in TIER3_EXACT_GUARDS[cid]
                if m.startswith(("Souls|", "Region|")) or m in loc_regions
            ]
            if t3_mems:
                new_members = t3_mems
                new_mode = "exact" if (len(t3_mems) == 1 and not t3_mems[0].startswith(("Souls|", "Region|"))) else "group"
        elif cid.startswith("cow#"):
            cow_name = cid.split("#", 1)[1]
            for s_name, _s_folder, _center, _rad, ap_loc, cow_guards in COW_SPOTS:
                if s_name == cow_name:
                    if ap_loc and ap_loc in loc_regions:
                        new_members = [ap_loc, *list(cow_guards)]
                        new_mode = "exact" if not cow_guards else "group"
                    elif cow_guards:
                        new_members = list(cow_guards)
                        new_mode = "group"
                    break

        if not new_members and ("#pots#" in cid or "#crates#" in cid) and cname:
            for pat, mem in N64_POT_NAMES:
                if re.search(pat, cname):
                    if mem.startswith("Region|") and mem[7:] in regions:
                        new_members = [age_sfx + mem if age_sfx else mem]
                        new_mode = "group"
                    elif mem.startswith("Souls|"):
                        new_members = [mem]
                        new_mode = "group"
                    elif mem in loc_regions:
                        new_members = [age_sfx + mem if age_sfx else mem]
                    break

        if not new_members and clean_lbl:
            for pat, locs in LABEL_LOCATIONS:
                m = re.match(pat, clean_lbl)
                if m:
                    expanded = [m.expand(loc_pat) if "\\" in loc_pat else loc_pat for loc_pat in locs]
                    if all(loc_name in loc_regions for loc_name in expanded):
                        new_members = [age_sfx + loc_name if age_sfx else loc_name for loc_name in expanded]
                        new_mode = "exact" if len(expanded) == 1 else "group"
                    break

        if not new_members and clean_lbl:
            for pat, reg, ev in LABEL_RULES:
                if re.match(pat, clean_lbl) and reg in regions:
                    new_members = [(age_sfx + "Region|" + reg) if age_sfx else ("Region|" + reg)]
                    if ev:
                        new_members.append("Souls|" + ev)
                    new_mode = "group"
                    break

        if (
            not new_members
            and lmode == "junk"
            and cid in (
                "HountedWasteland#crates#17072091790119450948",
                "HountedWasteland#pots#7610536230682784975",
                "HountedWasteland#pots#4476280516446896621",
                "HountedWasteland#pots#2769366735314972197",
                "HountedWasteland#pots#15199213860662802000",
            )
            and "Haunted Wasteland" in regions
        ):
            new_members = ["Child|Region|Haunted Wasteland"]
            new_mode = "group"

        if not new_members and lmode == "area" and folder in AREA_REGIONS and AREA_REGIONS[folder] in regions:
            reg = AREA_REGIONS[folder]
            new_members = [(age_sfx + "Region|" + reg) if age_sfx else ("Region|" + reg)]
            new_mode = "group"

        if new_members:
            virt[vkey] = new_members
            row["location"] = vkey
            row["logic"] = new_mode
            stats["area_upgraded" if lmode == "area" else "junk_upgraded"] += 1

    # Pass 2: Direct 1-to-1 label pinning + bijection elimination on multi-member 'group' clusters
    clusters: dict[tuple[str, tuple[str, ...]], list[str]] = defaultdict(list)
    for cid, row in checks_meta.items():
        if not isinstance(row, dict) or row.get("logic") != "group":
            continue
        vkey = str(row.get("location") or "")
        cur_v = virt.get(vkey) or []
        base_ap = tuple(
            sorted(
                split_age_member(str(m))[1]
                for m in cur_v
                if not str(m).startswith(("Souls|", "Region|"))
            )
        )
        if len(base_ap) > 1:
            folder = cid.split("#", 1)[0] if "#" in cid else ""
            clusters[(folder, base_ap)].append(cid)

    for (_folder, base_ap), cids in clusters.items():
        claimed_by_base: dict[str, list[tuple[str, str, list[str]]]] = defaultdict(list)
        multi_replica_pins: list[tuple[str, str, list[str]]] = []
        for cid in cids:
            row = checks_meta[cid]
            vkey = str(row.get("location") or "")
            cur_v = virt.get(vkey) or []
            guards = [str(m) for m in cur_v if str(m).startswith(("Souls|", "Region|"))]
            ap_mems = [str(m) for m in cur_v if not str(m).startswith(("Souls|", "Region|"))]
            cname = str((by_id.get(cid) or {}).get("name") or (by_id.get(cid) or {}).get("label") or "")
            cands = _candidate_norm_labels(cname)
            if not cands:
                continue
            matched = [m for m in ap_mems if _norm_label(split_age_member(m)[1]) in cands]
            if len(matched) == 1:
                base_m = split_age_member(matched[0])[1]
                if re.search(r"\s+\d+$", _norm_label(cname)) and _norm_label(cname) != _norm_label(base_m):
                    multi_replica_pins.append((cid, matched[0], guards))
                else:
                    claimed_by_base[base_m].append((cid, matched[0], guards))

        unique_claims = {bm: lst[0] for bm, lst in claimed_by_base.items() if len(lst) == 1}
        pinned_cids: set[str] = set()
        for _bm, (cid, m_full, guards) in unique_claims.items():
            vkey = str(checks_meta[cid]["location"])
            virt[vkey] = [m_full, *guards]
            if not guards:
                checks_meta[cid]["logic"] = "exact"
            pinned_cids.add(cid)
            stats["group_pinned"] += 1

        for cid, m_full, guards in multi_replica_pins:
            if cid not in pinned_cids:
                vkey = str(checks_meta[cid]["location"])
                virt[vkey] = [m_full, *guards]
                if not guards:
                    checks_meta[cid]["logic"] = "exact"
                pinned_cids.add(cid)
                stats["group_pinned"] += 1

        # Bijection elimination: when k checks correspond 1-to-1 to k AP locations, subtract unique claims
        if unique_claims and len(cids) == len(base_ap):
            for cid in cids:
                if cid in pinned_cids:
                    continue
                vkey = str(checks_meta[cid]["location"])
                cur_v = virt.get(vkey) or []
                guards = [str(m) for m in cur_v if str(m).startswith(("Souls|", "Region|"))]
                ap_mems = [str(m) for m in cur_v if not str(m).startswith(("Souls|", "Region|"))]
                kept = [m for m in ap_mems if split_age_member(m)[1] not in unique_claims]
                if kept and len(kept) < len(ap_mems):
                    virt[vkey] = [*kept, *guards]
                    if len(kept) == 1:
                        if not guards:
                            checks_meta[cid]["logic"] = "exact"
                        stats["group_pinned"] += 1
                    else:
                        stats["group_narrowed"] += 1

    logic.virtual = virt
    metadata["checks"] = checks_meta
    return stats


def compute_group_cardinality_caps(
    logic: Any,
    state: Any,
    best: Any,
    metadata: dict[str, Any] | None,
    completed_ids: set[str],
    result: dict[str, str],
) -> dict[str, tuple[str, int]]:
    """Apply bijection cardinality exhaustion to ``result`` and return ``{gid: (group_key, remaining_open_cap)}``.

    When ``k`` checks share ``k`` AP locations (1-to-1 bijection) and ``r < k`` of those AP
    locations are reachable in ``state``:
    - If ``completed_in_group >= r``, all reachable slots in the group have already been collected,
      so any remaining uncompleted checks in the group become ``'blocked'`` (or ``'unknown'`` if ``best`` reaches more).
    - Otherwise, at most ``r - completed_in_group`` of the remaining ``'partial'`` checks in that
      group can actually be collected right now, capping Area HUD counts accurately.
    """
    group_caps: dict[str, tuple[str, int]] = {}
    if logic is None or getattr(logic, "data", None) is None or not isinstance(metadata, dict):
        return group_caps
    virt = getattr(logic, "virtual", None) or {}
    checks_meta = metadata.get("checks") or {}

    clusters: dict[tuple[str, tuple[str, ...]], list[str]] = defaultdict(list)
    for gid, row in checks_meta.items():
        if not isinstance(row, dict):
            continue
        # Any un-upgraded whole-dungeon 'area' fallback on a real World is uncertain ('unknown'), not 'partial'
        if row.get("logic") == "area" and result.get(gid) == "partial":
            result[gid] = "unknown"
            continue
        if row.get("logic") != "group":
            continue
        vkey = str(row.get("location") or "")
        cur_v = virt.get(vkey) or []
        base_ap = tuple(
            sorted(
                split_age_member(str(m))[1]
                for m in cur_v
                if not str(m).startswith(("Souls|", "Region|"))
            )
        )
        if len(base_ap) > 1:
            folder = gid.split("#", 1)[0] if "#" in gid else ""
            clusters[(folder, base_ap)].append(gid)

    for (folder, base_ap), gids in clusters.items():
        if len(gids) != len(base_ap):
            continue
        # Count distinct base AP members reachable in current state and optimistic best state
        sample_v = virt.get(str(checks_meta[gids[0]].get("location") or "")) or []
        guards = [str(m) for m in sample_v if str(m).startswith(("Souls|", "Region|"))]
        if not all(logic.accessible(state, g) for g in guards):
            continue
        ap_mems = [str(m) for m in sample_v if not str(m).startswith(("Souls|", "Region|"))]
        reach_now = sum(1 for m in ap_mems if logic.accessible(state, m))
        reach_best = sum(1 for m in ap_mems if logic.accessible(best, m))
        done_in_grp = sum(1 for g in gids if g in completed_ids)
        rem_open = max(0, reach_now - done_in_grp)
        gkey = f"{folder}#grp#{hash(base_ap)}"
        for g in gids:
            if g in completed_ids:
                continue
            if result.get(g) == "partial":
                if rem_open <= 0:
                    result[g] = "blocked" if reach_best <= done_in_grp else "unknown"
                else:
                    group_caps[g] = (gkey, rem_open)
    return group_caps
