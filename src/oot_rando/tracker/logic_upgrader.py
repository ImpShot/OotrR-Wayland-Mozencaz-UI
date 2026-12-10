"""Runtime logic rule pin/cardinality helpers for TrackerSession & overlays.

Pins multi-member ``logic == 'group'`` rules 1-to-1 (both directly by check label and via
bijection elimination), upgrades ``area``/``junk`` checks from current source tables, and
computes cardinality-capped group bounds so partially open groups never inflate
``Now`` / ``Overall`` area check counts.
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
    "lh gs lab bean patch": "LH GS Bean Patch",
    "spt child lizalfos room chest": "Spirit Temple Child Climb East Chest",
    "spt first mirror chest": "Spirit Temple First Mirror Left Chest",
    "spt after armos switch hidden chest 1": "Spirit Temple Hallway Left Invisible Chest",
    "spt after armos switch hidden chest 2": "Spirit Temple Hallway Right Invisible Chest",
    "spt topmost sun chest": "Spirit Temple Topmost Chest",
    "llr gs tower": "LLR GS Back Wall",
    "llr gs tree behind house": "LLR GS Tree",
    "lh gs big tree": "LH GS Tree",
    "shadow gs falling spikes": "Shadow Temple GS Falling Spikes Room",
    "shadow gs invisible blade room": "Shadow Temple GS Invisible Blades Room",
    "shadow gs wind tunnel": "Shadow Temple GS Single Giant Pot",
    "wt gs upper central pillar": "Water Temple GS Central Pillar",
}

_AGE_SCOPABLE_EVENTS: frozenset[str] = frozenset({
    "Can Cut Shrubs",
    "Can Break Crate",
    "Can Stun Deku",
    "Kak Grotto Beehives Breakable",
    "HF Bushes Cuttable",
})


def _norm_label(text: str) -> str:
    cleaned = re.sub(r"\s*\((?:child|adult)\)\s*$", "", str(text or "").strip(), flags=re.IGNORECASE)
    cleaned = cleaned.replace("'", "")
    return re.sub(r"\s+", " ", cleaned).strip().casefold()


def _candidate_norm_labels(cname: str) -> set[str]:
    nl = _norm_label(cname)
    if not nl:
        return set()
    cands = {nl}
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


def _upgrade_age_scoped_event_guards(
    members: list[str],
    single_age: str | None,
    known_events: set[str],
) -> list[str]:
    if single_age not in ("child", "adult") or not members:
        return members
    age_title = "Child" if single_age == "child" else "Adult"
    upgraded: list[str] = []
    for mem in members:
        ms = str(mem)
        if not ms.startswith("Souls|"):
            upgraded.append(ms)
            continue
        new_toks: list[str] = []
        for tok in ms.split("|")[1:]:
            if tok in _AGE_SCOPABLE_EVENTS:
                cand = f"{age_title} {tok}"
                new_toks.append(cand if cand in known_events else tok)
            else:
                new_toks.append(tok)
        if new_toks:
            cand_m = "Souls|" + "|".join(new_toks)
            if cand_m not in upgraded:
                upgraded.append(cand_m)
    return upgraded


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

    from oot_rando.tracker.auto_tracker import infer_banc_age_only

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
    known_events: set[str] = {
        ev
        for r in regions.values()
        if isinstance(r, dict)
        for ev, _ in (r.get("events") or ())
    }

    # Pass 1: Upgrade 'area' checks and unmapped playable 'junk' checks using current source tables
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
        inferred_age = infer_banc_age_only(chk, row, cid)
        # Only emit explicit Child|/Adult| prefix when explicitly single-age by name or places
        low_cname = cname.rstrip().lower()
        has_explicit_age = low_cname.endswith(("(child)", "(adult)")) or bool(chk.get("places") or row.get("places"))
        age_sfx = (
            "Child|"
            if (has_explicit_age and inferred_age == "child")
            else ("Adult|" if (has_explicit_age and inferred_age == "adult") else "")
        )
        clean_lbl = re.sub(r"\s*\((?:child|adult)\)\s*$", "", cname, flags=re.IGNORECASE).strip()
        folder = cid.split("#", 1)[0] if "#" in cid else ""
        vkey = str(row.get("location") or f"Remake|{cid}")
        cur_v = list(virt.get(vkey) or [])
        existing_soul_guards = [str(m) for m in cur_v if str(m).startswith("Souls|")]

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
                (age_sfx + m if (age_sfx and not m.startswith("Souls|") and not split_age_member(m)[0]) else m)
                for m in TIER3_EXACT_GUARDS[cid]
                if m.startswith(("Souls|", "Region|"))
                or split_age_member(m)[1].startswith("Region|")
                or split_age_member(m)[1] in loc_regions
            ]
            if t3_mems:
                new_members = t3_mems
                new_mode = (
                    "exact"
                    if (
                        len(t3_mems) == 1
                        and not t3_mems[0].startswith(("Souls|", "Region|"))
                        and not split_age_member(t3_mems[0])[1].startswith("Region|")
                    )
                    else "group"
                )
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

        if not new_members and lmode == "area" and folder in AREA_REGIONS and AREA_REGIONS[folder] in regions:
            reg = AREA_REGIONS[folder]
            new_members = [(age_sfx + "Region|" + reg) if age_sfx else ("Region|" + reg)]
            new_mode = "group"

        if new_members:
            if lmode == "area" and existing_soul_guards:
                for sg in existing_soul_guards:
                    if sg not in new_members:
                        new_members.append(sg)
                if new_mode == "exact" and any(
                    not tok.startswith(("Soul (", "Small Key ("))
                    for m in new_members
                    if m.startswith("Souls|")
                    for tok in m.split("|")[1:]
                ):
                    new_mode = "group"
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
                and not split_age_member(str(m))[1].startswith("Region|")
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
            guards = [
                str(m)
                for m in cur_v
                if str(m).startswith(("Souls|", "Region|"))
                or split_age_member(str(m))[1].startswith("Region|")
            ]
            ap_mems = [
                str(m)
                for m in cur_v
                if not str(m).startswith(("Souls|", "Region|"))
                and not split_age_member(str(m))[1].startswith("Region|")
            ]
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
                guards = [
                    str(m)
                    for m in cur_v
                    if str(m).startswith(("Souls|", "Region|"))
                    or split_age_member(str(m))[1].startswith("Region|")
                ]
                ap_mems = [
                    str(m)
                    for m in cur_v
                    if not str(m).startswith(("Souls|", "Region|"))
                    and not split_age_member(str(m))[1].startswith("Region|")
                ]
                kept = [m for m in ap_mems if split_age_member(m)[1] not in unique_claims]
                if kept and len(kept) < len(ap_mems):
                    virt[vkey] = [*kept, *guards]
                    if len(kept) == 1:
                        if not guards:
                            checks_meta[cid]["logic"] = "exact"
                        stats["group_pinned"] += 1
                    else:
                        stats["group_narrowed"] += 1

    # Pass 3: Upgrade generic shrub/crate/stun/beehive/bush events on single-age checks
    if known_events:
        for cid, row in checks_meta.items():
            if not isinstance(row, dict):
                continue
            vkey = str(row.get("location") or "")
            cur_v = virt.get(vkey)
            if not cur_v:
                continue
            single_age = infer_banc_age_only(by_id.get(cid), row, cid)
            if not single_age:
                non_souls = [str(m) for m in cur_v if not str(m).startswith("Souls|")]
                if non_souls:
                    prefixes = {split_age_member(m)[0] for m in non_souls}
                    if len(prefixes) == 1 and None not in prefixes:
                        single_age = next(iter(prefixes))
            if single_age in ("child", "adult"):
                virt[vkey] = _upgrade_age_scoped_event_guards(cur_v, single_age, known_events)

    # Pass 4: Migrate legacy Kakariko grotto beehives from Kak Open Grotto -> Kak Redead Grotto
    # (in the 2026 remake all 14 Kakariko grotto beehives sit inside the bombable Kak Redead Grotto).
    if "Kak Redead Grotto" in regions:
        for cid, row in checks_meta.items():
            if not isinstance(row, dict) or not cid.startswith("KakarikoVillage#beehives#"):
                continue
            vkey = str(row.get("location") or "")
            cur_v = virt.get(vkey)
            if not cur_v:
                continue
            updated_v = [
                (m.replace("Region|Kak Open Grotto", "Region|Kak Redead Grotto") if "Region|Kak Open Grotto" in str(m) else m)
                for m in cur_v
            ]
            if updated_v != cur_v:
                virt[vkey] = updated_v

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
    """Apply bijection cardinality exhaustion to ``result`` and return ``{gid: (group_key, remaining_open_cap)}``."""
    group_caps: dict[str, tuple[str, int]] = {}
    if logic is None or getattr(logic, "data", None) is None or not isinstance(metadata, dict):
        return group_caps
    virt = getattr(logic, "virtual", None) or {}
    checks_meta = metadata.get("checks") or {}

    clusters: dict[tuple[str, tuple[str, ...]], list[str]] = defaultdict(list)
    for gid, row in checks_meta.items():
        if not isinstance(row, dict):
            continue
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
                and not split_age_member(str(m))[1].startswith("Region|")
            )
        )
        if len(base_ap) > 1:
            folder = gid.split("#", 1)[0] if "#" in gid else ""
            clusters[(folder, base_ap)].append(gid)

    for (folder, base_ap), gids in clusters.items():
        if len(gids) != len(base_ap):
            continue
        now_bases: set[str] = set()
        best_bases: set[str] = set()
        for g in gids:
            gv = virt.get(str(checks_meta[g].get("location") or "")) or []
            g_guards = [
                str(m)
                for m in gv
                if str(m).startswith(("Souls|", "Region|"))
                or split_age_member(str(m))[1].startswith("Region|")
            ]
            g_others = [
                str(m)
                for m in gv
                if not str(m).startswith(("Souls|", "Region|"))
                and not split_age_member(str(m))[1].startswith("Region|")
            ]
            if all(logic.accessible(state, gd) for gd in g_guards):
                for m in g_others:
                    if logic.accessible(state, m):
                        now_bases.add(split_age_member(m)[1])
            if all(logic.accessible(best, gd) for gd in g_guards):
                for m in g_others:
                    if logic.accessible(best, m):
                        best_bases.add(split_age_member(m)[1])
        reach_now = len(now_bases)
        reach_best = len(best_bases)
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
