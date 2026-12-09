"""Headless real-time memory telemetry and passive logic anomaly detector.

Hooks into Longshot / Hookshot (or emulator) GameDataMgr strictly read-only via
:mod:`oot_rando.tracker.live_memory` and records:
- Broken pots, crates, rocks, bushes, beehives, trees (both randomized checks AND
  vanilla skipped actors, with exact skip reasons such as ``DropTable_Obj_Heart``)
- Items & checks collected, inventory deltas, dungeon keys/keyrings/souls
- Shop & business scrub purchases, expected prices vs observed ``-ΔRupees``, wallet
  capacities, and ``SoldOutGameData`` gates
- Zone / sub-area / age transitions and 3D ``(x, y, z)`` coordinates
- Passive logic bug detection: ``OUT_OF_LOGIC_COLLECTION`` (collected while ``blocked``),
  ``WRONG_AGE_COLLECTION``, ``UNKNOWN_LOGIC_COLLECTED`` (``logic == 'junk'`` without rule),
  and ``SHOP_PRICE_ANOMALY``
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

from oot_rando.catalog import forging
from oot_rando.catalog.hashing import murmur3
from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_nup import Nup
from oot_rando.formats.inspect_resources import decompress, dictionaries
from oot_rando.game.extra_sources import (
    AFTER_GANONDORF,
    CHILD_WALLET,
    COW_SPOTS,
    SCRUB_GIFTS,
    TIER3_SCRUB_DROP_PRESENCE,
    _match_cow_spot,
    scrub_price,
)
from oot_rando.game.item_forms import SHOP_PRICE
from oot_rando.game.randomizer_categories import candidate_category
from oot_rando.game.remake_world import inaccessible_child_actor
from oot_rando.tracker import auto_tracker
from oot_rando.tracker.auto_tracker import (
    BOMBCHU_ISGET_HASHES,
    BOMBCHU_STOCK_INT_HASH,
    CURRENT_BANC_STR_HASH,
    CURRENT_BGM_STR_HASH,
    CURRENT_LIFE_INT_HASH,
    CURRENT_MP_INT_HASH,
    GOLD_TOKEN_INT_HASH,
    HEART_PIECE_INT_HASH,
    MAX_LIFE_INT_HASH,
    MAX_MP_INT_HASH,
    RUPEE_INT_HASH,
    TrackerSession,
    _extract_player_pos,
    is_trap_check,
    played_age,
    resolve_current_area,
    resolve_forging_progress,
    resolve_snapshot_inventory,
)
from oot_rando.tracker.live_memory import LiveEventState, LiveGameData, LiveUnavailable

# Noisy runtime int/vector hashes that tick every frame (timers, physics counters, positions)
_NOISY_SCALAR_STRINGS = (
    "PlayTime",
    "Frame",
    "Timer",
    "Time",
    "Angle",
    "Speed",
    "Camera",
)

_ENV_CATEGORIES = frozenset({"pots", "crates", "rocks", "bushes", "beehives", "trees"})

_VANILLA_WARE_LABELS: dict[str, str] = {
    "Shop_ArrowBundle_01": "Arrows (10)",
    "Shop_ArrowBundle_02": "Arrows (30)",
    "Shop_ArrowBundle_03": "Arrows (50)",
    "Shop_BombBundle_01": "Bombs (5)",
    "Shop_BombBundle_02": "Bombs (10)",
    "Shop_BombBundle_03": "Bombs (20)",
    "Shop_BombBundle_04": "Bombs (30)",
    "Shop_BombchuBundle_01": "Bombchus (10)",
    "Shop_BombchuBundle_02": "Bombchus (20)",
    "Shop_BombchuBundle_03": "Bombchus (5)",
    "Shop_DekuNutBundle_01": "Deku Nuts (5)",
    "Shop_DekuNutBundle_02": "Deku Nuts (10)",
    "Shop_DekuSeedBundle_01": "Deku Seeds (30)",
    "Shop_DekuSeedBundle_02": "Deku Seeds (30)",
    "Shop_DekuStick": "Deku Stick (1)",
    "Shop_Heart": "Recovery Heart",
    "Shop_MagicJar_Small": "Small Magic Jar",
    "Shop_MagicJar_Large": "Large Magic Jar",
    "Shop_Weapon_Shield_Deku": "Deku Shield",
    "Shop_Weapon_Shield_Hylian": "Hylian Shield",
    "Shop_Armor_Goron": "Goron Tunic",
    "Shop_Armor_Zora": "Zora Tunic",
    "Shop_Bottle_RedPotion": "Red Potion",
    "Shop_Bottle_GreenPotion": "Green Potion",
    "Shop_Bottle_BluePotion": "Blue Potion",
    "Shop_Bottle_Fairy": "Bottled Fairy",
    "Shop_Bottle_Fish": "Bottled Fish",
    "Shop_Bottle_BlueFire": "Blue Fire",
    "Shop_Bottle_Bug": "Bottled Bugs",
    "Shop_Bottle_Milk": "Lon Lon Milk",
    "Shop_Bottle_HalfMilk": "Lon Lon Milk (Half)",
    "Shop_Bottle_Poe": "Poe Soul",
    "Shop_Bottle_BigPoe": "Big Poe Soul",
}

_RUPEE_ITEM_VALUES: dict[str, int] = {
    "Green Rupee": 1,
    "Rupee (1)": 1,
    "Blue Rupee": 5,
    "Rupees (5)": 5,
    "Red Rupee": 20,
    "Rupees (20)": 20,
    "Purple Rupee": 50,
    "Rupees (50)": 50,
    "Huge Rupee": 200,
    "Gold Rupee": 200,
    "Rupees (200)": 200,
}

# Multi-level minigames patched by patching/minigame_rewards.py (+ story_fixes.py) so a
# single win automatically awards all prize tiers in one chain.
MULTI_PRIZE_MINIGAMES: tuple[dict[str, Any], ...] = (
    {
        "key": "bombchu_bowling",
        "label": "Bombchu Bowling",
        "check_ids": frozenset(
            {
                "npc#Market Bombchu Bowling First Prize",
                "npc#Market Bombchu Bowling Second Prize",
                "ap#Market Bombchu Bowling First Prize",
                "ap#Market Bombchu Bowling Second Prize",
            }
        ),
        "allowed_ages": ("child",),
        # story_fixes.open_bombchu_bowling opens the alley for Child Link without
        # Dodongo's Cavern / Bomb Bag (bowling supplies its own 10 chus) and
        # minigame_rewards.bowling_all_prizes chains 1st prize -> 2nd prize -> 10 Bombchus on 1 win.
        "open_without_vanilla_gate": True,
        "feature": "open_bombchu_bowling + bowling_all_prizes",
    },
    {
        "key": "horseback_archery",
        "label": "Horseback Archery",
        "check_ids": frozenset(
            {
                "npc#GF HBA 1000 Points",
                "npc#GF HBA 1500 Points",
                "ap#GF HBA 1000 Points",
                "ap#GF HBA 1500 Points",
            }
        ),
        "allowed_ages": ("adult",),
        "open_without_vanilla_gate": False,
        "feature": "archery_all_prizes",
    },
    {
        "key": "ocarina_memory_game",
        "label": "Ocarina Memory Game",
        "check_ids": frozenset(
            {
                "npc#LW Ocarina Memory Game",
                "ap#LW Ocarina Memory Game",
            }
        ),
        "allowed_ages": ("child",),
        "open_without_vanilla_gate": False,
        "feature": "memory_game_all_rewards",
    },
)

_MINIGAME_BY_CHECK_ID: dict[str, dict[str, Any]] = {
    cid: group for group in MULTI_PRIZE_MINIGAMES for cid in group["check_ids"]
}


def minigame_group_for_check(cid: str) -> dict[str, Any] | None:
    """Return the multi-prize minigame metadata if ``cid`` is auto-chained by minigame_rewards.py."""
    return _MINIGAME_BY_CHECK_ID.get(cid)


def format_vanilla_ware(vanilla_ware: str, slot: int | None = None, gate: str = "") -> str:
    """Human-readable description of what vanilla OoT expects on a shop/scrub slot."""
    if not vanilla_ware:
        return ""
    friendly = _VANILLA_WARE_LABELS.get(vanilla_ware)
    base = f"{friendly} [{vanilla_ware}]" if friendly else vanilla_ware
    if slot is not None:
        base = f"{base} (slot {slot})"
    if gate:
        base = f"{base} — {gate}"
    return base


def default_debugger_log_dir() -> Path:
    """Writable user-level log directory safe inside read-only AppImage mounts & Program Files."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or (Path.home() / "AppData" / "Local"))
        cand = base / "ootr-logic-debugger" / "logs"
    else:
        xdg = os.environ.get("XDG_STATE_HOME") or os.environ.get("XDG_DATA_HOME")
        base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
        cand = base / "ootr-logic-debugger" / "logs"
    try:
        cand.mkdir(parents=True, exist_ok=True)
        return cand
    except OSError:
        import tempfile

        fb = Path(tempfile.gettempdir()) / "ootr-logic-debugger" / "logs"
        fb.mkdir(parents=True, exist_ok=True)
        return fb


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _local_hms() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def wallet_capacity_for_level(wallet_level: int) -> int:
    """2026 remake wallet capacities: 200 (Child), 500 (Adult), 1000 (Giant's)."""
    if wallet_level >= 2:
        return 1000
    if wallet_level == 1:
        return 500
    return CHILD_WALLET


def check_category_from_id(cid: str, row: dict[str, Any] | None = None) -> str:
    if "#pots#" in cid:
        return "pots"
    if "#crates#" in cid:
        return "crates"
    if "#rocks#" in cid:
        return "rocks"
    if "#bushes#" in cid:
        return "bushes"
    if "#beehives#" in cid:
        return "beehives"
    if "#trees#" in cid:
        return "trees"
    if cid.startswith("cow#") or "#cow#" in cid:
        return "cow"
    if "#shop#" in cid:
        return "shop"
    if cid.startswith("scrub#") or "#scrub#" in cid:
        return "scrub"
    if "#gs#" in cid:
        return "skulltula"
    if "#free#" in cid:
        return "freestanding"
    if cid.startswith("song#"):
        return "song"
    if cid.startswith("npc#"):
        return "npc"
    if cid.startswith(("fairy#", "fairy_fountain#")):
        return "fairy"
    if cid.startswith("gerudo_card#"):
        return "gerudo_card"
    if cid.startswith("master_sword#"):
        return "master_sword"
    if cid.startswith("triforce#"):
        return "triforce"
    if cid.startswith("boss#") or cid.startswith("bossheart#"):
        return "boss"
    kind = str((row or {}).get("kind") or "").strip().lower()
    if kind:
        return kind
    return "chest"


@dataclass
class ActorEntry:
    banc_stem: str
    map_file: str
    hash_u64: int
    vanilla_gyaml: str
    modded_gyaml: str
    category: str
    x: float
    y: float
    z: float
    room: int | None
    randomized: bool
    check_id: str = ""
    check_name: str = ""
    planned_item: str = ""
    skip_reason: str = ""


@dataclass
class ShopEntry:
    check_id: str
    name: str
    region: str
    kind: str  # "shop" or "scrub"
    slot: int | None
    vanilla_ware: str
    actor: str
    planned_item: str
    expected_price: int | None
    price_source: str
    randomized: bool
    collection_hash: int | None
    sold_out_gate: str = ""
    observed_paid: int | None = None
    purchased_at: str = ""


@dataclass
class StaticAuditIssue:
    severity: str  # "HIGH" | "MEDIUM" | "INFO"
    code: str
    check_id: str
    check_name: str
    region: str
    detail: str


@dataclass
class LogicAnomaly:
    timestamp: str
    hms: str
    severity: str  # "CRITICAL" | "HIGH" | "MEDIUM"
    code: str
    check_id: str
    check_name: str
    region: str
    category: str
    planned_item: str
    pre_access: str
    available_ages: list[str]
    logic_mode: str
    logic_location: str
    player_age: str
    area: str
    banc: str
    pos: tuple[float, float, float] | None
    rupees_before: int | None
    rupees_after: int | None
    wallet_cap: int
    missing_souls: list[str]
    inventory_snapshot: dict[str, int]
    explanation: str
    vanilla_expected: str = ""
    modded_actor: str = ""
    inventory_gained: list[str] = field(default_factory=list)
    expected_price: int | None = None
    observed_paid: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DebugEvent:
    seq: int
    timestamp: str
    hms: str
    kind: str  # ZONE | POT | CRATE | ENV | CHECK | SHOP | ITEM | ANOMALY | FLAG | NOTE | SYSTEM
    severity: str  # INFO | OK | WARN | CRITICAL
    area: str
    banc: str
    age: str
    pos: tuple[float, float, float] | None
    summary: str
    check_id: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _infer_actor_skip_reason(banc_rel: str, actor: dict[str, Any], cat: str) -> str:
    if inaccessible_child_actor(banc_rel, actor):
        return "inaccessible_child_map_vanilla"
    dyn = actor.get("Dynamic") if isinstance(actor.get("Dynamic"), dict) else {}
    gyaml = str(actor.get("Gyaml") or "")
    if cat == "cow" or gyaml.startswith("Animal_Cow"):
        return "unshuffled_cow (shuffle_cows=off)"
    if "DreamWorld" in banc_rel or gyaml.endswith("_Dream"):
        return "dream_boss_rush_actor"
    if "SupplyItemResetSystem" in gyaml or dyn.get("IsSupplyItemReset"):
        return "supply_reset_actor_excluded"
    if "Respawn" in gyaml:
        return "respawn_actor_excluded"
    if actor.get("Presence") and str((actor.get("Presence") or {}).get("FlagName") or "") not in TIER3_SCRUB_DROP_PRESENCE:
        return "presence_gated_actor"
    if cat in ("pots", "crates", "rocks", "bushes", "beehives", "trees"):
        dt = dyn.get("Drop__DropTable") or dyn.get("Drop__DropTableOverWrite")
        if dt == "None":
            return "empty_drop_table (None)"
        if dt and cat in ("beehives", "trees"):
            return f"vanilla_drop_table ({dt})"
        da = dyn.get("Drop__DropActor")
        if da == "Obj_Fairy":
            return "vanilla_fairy_preserved (Obj_Fairy)"
        if any(k in dyn for k in ("Drop__CheckActor", "Drop__DropActor_Substitute", "GetEventName")):
            return "special_drop_or_event_preserved"
        return "unshuffled_in_seed_settings"
    if cat == "world_chests" or gyaml.startswith("Obj_TBox"):
        if "GetEventName" in dyn:
            return f"special_chest_event ({dyn['GetEventName']})"
        return "unshuffled_chest"
    return "vanilla_unshuffled"


_RELEVANT_RADAR_CATEGORIES = frozenset(
    {
        "pots",
        "crates",
        "rocks",
        "bushes",
        "beehives",
        "trees",
        "cow",
        "cows",
        "world_chests",
        "chest",
        "loose_items",
        "freestanding",
        "scrubs",
        "scrub",
        "shop",
        "skulltula",
    }
)


def _actor_broad_category(actor: dict[str, Any]) -> str:
    g = str(actor.get("Gyaml") or "")
    if g.startswith(("Land_", "DropKeepAwayArea_", "Obj_Common_Fragment_", "EftLoc_", "Camera", "PushAirWall", "ForbidAuto")):
        return ""
    if g.startswith("Animal_Cow"):
        return "cow"
    cat = candidate_category(actor)
    if cat in _RELEVANT_RADAR_CATEGORIES:
        return cat
    low = g.lower()
    if "pot" in low and not g.startswith("Shop_"):
        return "pots"
    if any(w in low for w in ("woodbox", "crate", "kibako", "barrel")):
        return "crates"
    if "brokenrock" in low or "liftrock" in low:
        return "rocks"
    if "bush" in low or "grass" in low:
        return "bushes"
    if "beehive" in low:
        return "beehives"
    if g.startswith("Shop_"):
        return "shop"
    if "scrub_business" in low:
        return "scrub"
    if g.startswith("Obj_TBox") and not g.endswith(("_NoBake", "Pedestal_A_01")):
        return "chest"
    if "token_gold" in low or "skulltula" in low:
        return "skulltula"
    if g.startswith(("Obj_Heart", "Obj_Rupee", "Obj_Rando", "Drop_Rando")):
        return "freestanding"
    return ""


class WorldDebugIndex:
    """Indexes seed metadata (`checks.json`, `tracking.json`, `manifest.json`), shop prices, and `.nup` Banc actors."""

    def __init__(self, seed_dir: Path | None = None, nup_path: Path | None = None) -> None:
        self.seed_dir: Path | None = Path(seed_dir) if seed_dir else None
        self.nup_path: Path | None = Path(nup_path) if nup_path else None
        self.manifest: dict[str, Any] = {}
        self.checks_list: list[dict[str, Any]] = []
        self.checks_by_id: dict[str, dict[str, Any]] = {}
        self.tracking: dict[str, Any] = {}
        self.tracking_checks: dict[str, dict[str, Any]] = {}
        self.seed_id: str = ""
        self.seed_marker: int | None = None

        # Reverse flag indexes
        self.bool_to_checks: dict[int, list[str]] = {}
        self.bool64_to_checks: dict[int, list[str]] = {}
        self.hash_u64_to_check: dict[int, str] = {}

        # Banc actors: banc_stem (e.g. 'DodongoCavern', 'DeathMountainCrater_Adult') -> list[ActorEntry]
        self.actors_by_banc: dict[str, list[ActorEntry]] = {}
        self.actors_by_hash: dict[int, list[ActorEntry]] = {}

        # Shops & Scrubs
        self.shops_by_id: dict[str, ShopEntry] = {}
        self.pouch_prices: dict[str, int] = {}

        # Known GameData hash -> readable flag name
        self.flag_names: dict[int, str] = {
            RUPEE_INT_HASH: "PlayerStatus.CurrentRupee",
            MAX_LIFE_INT_HASH: "PlayerStatus.MaxLife",
            CURRENT_LIFE_INT_HASH: "PlayerStatus.Life",
            CURRENT_MP_INT_HASH: "PlayerStatus.MP",
            MAX_MP_INT_HASH: "PlayerStatus.MaxMP",
            HEART_PIECE_INT_HASH: "PouchData.Obj_Heart_Piece",
            GOLD_TOKEN_INT_HASH: "PouchData.Item_Token_Gold",
            CURRENT_BANC_STR_HASH: "Sequence_CurrentBanc",
            CURRENT_BGM_STR_HASH: "Sequence_CurrentBGM",
            0xCEA220D3: "Sequence_IsChildhood",
            268612710: "Quest.StoneOfFire",
            2466661925: "StoneOfFire.Cleared",
            1406867110: "GotBlueFire",
        }
        for known_flag in (
            "Goto_HyruleCastle",
            "Goto_HyruleCastle_IsAfter_Step03_02_Exp",
            "HavePlayedEvent.Dm_MelodyGet_Epona",
            "Forbid_MelodyGet_Epona",
            "ForbidEponaSong",
            "EponaEscape",
            "Malon_FirstTalk",
            "RandoEponaSong_Ready",
            "Get_Epona_IsAfter_ReadyForGetEponaSong_Exp",
            "Get_Epona_IsAfter_AfterGetEponaSong_Exp",
            "Get_Epona_IsCompleted_Exp",
            "IsGet.Weapon_Range_Bow",
            "PouchData.Weapon_Range_Bow.StockNum",
            "IsGet.Item_Arrow_Fire",
            "IsGet.Item_Arrow_Ice",
            "IsGet.Item_Arrow_Light",
            "PouchData.Item_Arrow_Fire.StockNum",
            "PouchData.Item_Arrow_Ice.StockNum",
            "PouchData.Item_Arrow_Light.StockNum",
            "RandoHeldArrow.Fire",
            "RandoHeldArrow.Ice",
            "RandoHeldArrow.Light",
            "IsGet.Item_Held_Fire",
            "IsGet.Item_Held_Ice",
            "IsGet.Item_Held_Light",
            "PouchData.Item_Held_Fire.StockNum",
            "PouchData.Item_Held_Ice.StockNum",
            "PouchData.Item_Held_Light.StockNum",
            "IsGet.Item_Ocarina_Fairy",
            "IsGet.Item_Ocarina_Time",
            "PouchData.Item_Ocarina_Fairy.StockNum",
            "PouchData.Item_Ocarina_Time.StockNum",
            "MiniGame_BombchuBowling_ClearFirstTime",
            "MiniGame_BombchuBowling_ClearSecondTime",
            "MiniGame_BombchuBowling_ClearThirdTime",
            "Minigame_SkullKidSession_CurrentGradeSoundNumForSession",
            "Minigame_SkullKidSession_IsGetHeartPiece",
            "RandoHint.StallTicks",
            "RandoHint.ActiveStep",
            "RandoHint.Stage",
            "Goto_HyruleCastle_IsCompleted_Exp",
            "DoorOfTime_IsAfter_Step05_Exp",
            "IsGet.Item_ClaimCheck",
            "PouchData.Item_ClaimCheck.StockNum",
            "IsGet.Armor_Child_Mask_Bunny",
            *(f"RandoHint.Seen.{i}" for i in range(1, 160)),
            *(f"IsGet.RandoCow_{re.sub(r'[^A-Za-z0-9]+', '_', cs[0]).strip('_')}" for cs in COW_SPOTS),
            *(f"IsGet.{comp.actor}" for comp in forging.COMPONENTS),
            *(f"PouchData.{comp.actor}.StockNum" for comp in forging.COMPONENTS),
            *(f"RandoCraft.{recipe.id}" for recipe in forging.RECIPES),
        ):
            self.flag_names.setdefault(murmur3(known_flag), known_flag)

        self.static_issues: list[StaticAuditIssue] = []
        self._load()

    def _load(self) -> None:
        if self.seed_dir and self.seed_dir.is_dir():
            self._load_seed(self.seed_dir)
        if self.nup_path and self.nup_path.is_file():
            self._load_nup_and_modded_bancs(self.nup_path, self.seed_dir)
        elif self.seed_dir and self.seed_dir.is_dir():
            self._load_modded_pouch_prices_without_nup(self.seed_dir)
        self._build_shop_index()
        if self.seed_dir and self.seed_dir.is_dir():
            self.static_issues = self._run_static_audit()

    def _load_seed(self, sdir: Path) -> None:
        mf_p = sdir / "manifest.json"
        ch_p = sdir / "checks.json"
        tr_p = sdir / "tracking.json"
        if mf_p.is_file():
            try:
                self.manifest = json.loads(mf_p.read_text(encoding="utf-8"))
                self.seed_id = str(self.manifest.get("seed_id") or "")
                for cow_rec in ((self.manifest.get("skips") or {}).get("cows") or ()):
                    if isinstance(cow_rec, dict) and cow_rec.get("flag"):
                        cflag = str(cow_rec["flag"])
                        self.flag_names.setdefault(murmur3(cflag), cflag)
                auto_skip_meta = (self.manifest.get("skips") or {}).get("auto_skip_cutscenes")
                if isinstance(auto_skip_meta, dict):
                    for dm_id in auto_skip_meta.get("bypassed_timelines") or ():
                        hpe = f"HavePlayedEvent.{dm_id}"
                        self.flag_names.setdefault(murmur3(hpe), hpe)
                    for pre_flag in auto_skip_meta.get("premarked_flags") or ():
                        pf = str(pre_flag)
                        self.flag_names.setdefault(murmur3(pf), pf)
                # Register 0.12.35 Bow-gated arrows, auto-skip premarks, and AP mailbox flags
                for known_flag in (
                    "RandoHeldArrow.Fire",
                    "RandoHeldArrow.Ice",
                    "RandoHeldArrow.Light",
                    "RandoAP.Pending",
                    "HavePlayedEvent.Dm_TimeTemple_0000",
                    "HavePlayedEvent.Dm_TimeTemple_0020",
                    "HavePlayedEvent.Dm_TimeTemple_0065",
                    "HavePlayedEvent.Dm_DodongoCave_0000",
                    "HavePlayedEvent.Dm_GerudoValley_0000",
                    "Goto_WaterTemple",
                    "Market_Child_FoundMasterSword",
                    "Market_Child_TimeTemple_DeleteLightShaft_FirstTime_00",
                ):
                    self.flag_names.setdefault(murmur3(known_flag), known_flag)
            except Exception:
                self.manifest = {}
        if ch_p.is_file():
            try:
                raw = json.loads(ch_p.read_text(encoding="utf-8"))
                self.checks_list = list(raw.get("checks") or [])
                self.checks_by_id = {str(c["id"]): c for c in self.checks_list if isinstance(c, dict) and c.get("id")}
            except Exception:
                self.checks_list = []
        if tr_p.is_file():
            try:
                raw_tr = json.loads(tr_p.read_text(encoding="utf-8"))
                self.tracking = raw_tr.get("tracker") if isinstance(raw_tr.get("tracker"), dict) else raw_tr
                self.tracking_checks = dict(self.tracking.get("checks") or {})
                if not self.seed_id:
                    self.seed_id = str(self.tracking.get("seed_id") or "")
                sm = self.tracking.get("seed_marker")
                if sm is not None:
                    self.seed_marker = int(sm)
                    self.flag_names[self.seed_marker] = f"Rando.SeedMarker ({self.seed_id[:8]})"
            except Exception:
                self.tracking = {}

        for cid, meta in self.tracking_checks.items():
            if not isinstance(meta, dict):
                continue
            # Extract trailing u64 actor hash from check ID when present
            tail = cid.rsplit("#", 1)[-1]
            if tail.isdigit():
                try:
                    self.hash_u64_to_check[int(tail)] = cid
                except ValueError:
                    pass
            coll = meta.get("collection")
            if isinstance(coll, dict) and coll.get("hash"):
                try:
                    h = int(coll["hash"])
                except (TypeError, ValueError):
                    continue
                ctype = coll.get("type")
                if ctype == "bool":
                    self.bool_to_checks.setdefault(h, []).append(cid)
                    cname = (self.checks_by_id.get(cid) or {}).get("name") or cid
                    self.flag_names[h] = f"Check[{cname}]"
                elif ctype == "bool64":
                    self.bool64_to_checks.setdefault(h, []).append(cid)

        for inv_row in self.tracking.get("inventory") or []:
            if isinstance(inv_row, dict) and inv_row.get("hash") and inv_row.get("item"):
                try:
                    self.flag_names.setdefault(int(inv_row["hash"]), f"Inv[{inv_row['item']}]")
                except (TypeError, ValueError):
                    pass
        for soul_row in self.tracking.get("souls") or []:
            if isinstance(soul_row, dict) and soul_row.get("hash") and soul_row.get("item"):
                try:
                    self.flag_names.setdefault(int(soul_row["hash"]), f"Soul[{soul_row['item']}]")
                except (TypeError, ValueError):
                    pass
        for key_row in self.tracking.get("keys") or []:
            if isinstance(key_row, dict):
                dname = str(key_row.get("dungeon") or "")
                small = key_row.get("small")
                if isinstance(small, dict):
                    for field_lbl in ("found", "held", "ring"):
                        if small.get(field_lbl):
                            try:
                                self.flag_names.setdefault(int(small[field_lbl]), f"Key.{dname}.{field_lbl}")
                            except (TypeError, ValueError):
                                pass
                boss = key_row.get("boss")
                if isinstance(boss, dict) and boss.get("hash"):
                    try:
                        self.flag_names.setdefault(int(boss["hash"]), f"BossKey.{dname}")
                    except (TypeError, ValueError):
                        pass

    def _load_modded_pouch_prices_without_nup(self, sdir: Path) -> None:
        rsdb_dir = sdir / "romfs" / "RSDB"
        if not rsdb_dir.is_dir():
            return
        for p in sorted(rsdb_dir.glob("PouchActorInfo*.byml")):
            try:
                doc = byml_codec.load(p.read_bytes())["root"]
                for row in doc:
                    if isinstance(row, dict) and "__RowId" in row and "BuyingPrice" in row:
                        self.pouch_prices[str(row["__RowId"])] = int(row["BuyingPrice"])
            except Exception:
                pass

    def _load_nup_and_modded_bancs(self, nup_path: Path, sdir: Path | None) -> None:
        nup = Nup(nup_path)
        try:
            dicts = dictionaries(nup)
            # 1) Load PouchActorInfo prices (vanilla + modded override)
            pouch_members = sorted(m for m in nup.entries if "/romfs/RSDB/PouchActorInfo" in m and m.endswith(".zs"))
            if pouch_members:
                try:
                    pdoc = byml_codec.load(decompress(nup.read(pouch_members[-1]), dicts))["root"]
                    for row in pdoc:
                        if isinstance(row, dict) and "__RowId" in row and "BuyingPrice" in row:
                            self.pouch_prices[str(row["__RowId"])] = int(row["BuyingPrice"])
                except Exception:
                    pass
            if sdir and (sdir / "romfs" / "RSDB").is_dir():
                for pf in sorted((sdir / "romfs" / "RSDB").glob("PouchActorInfo*.zs")):
                    try:
                        pdoc = byml_codec.load(decompress(pf.read_bytes(), dicts))["root"]
                        for row in pdoc:
                            if isinstance(row, dict) and "__RowId" in row and "BuyingPrice" in row:
                                self.pouch_prices[str(row["__RowId"])] = int(row["BuyingPrice"])
                    except Exception:
                        pass

            # 2) Load GameDataList ASCII flag strings for human-readable raw flag watch
            gdl_Candidates: list[bytes] = []
            if sdir and (sdir / "romfs" / "GameData").is_dir():
                for gf in sorted((sdir / "romfs" / "GameData").glob("*.zs")):
                    try:
                        gdl_Candidates.append(decompress(gf.read_bytes(), dicts))
                    except Exception:
                        pass
            if not gdl_Candidates:
                gm = sorted(m for m in nup.entries if "/romfs/GameData/GameDataList" in m and m.endswith(".zs"))
                if gm:
                    try:
                        gdl_Candidates.append(decompress(nup.read(gm[-1]), dicts))
                    except Exception:
                        pass
            for raw_gdl in gdl_Candidates:
                for match in re.findall(rb"[A-Za-z][A-Za-z0-9_.\-]{3,72}", raw_gdl):
                    s = match.decode("ascii", "ignore")
                    self.flag_names.setdefault(murmur3(s), s)

            # 3) Index all Banc maps (effective latest '1/romfs/Banc/...' + modded seed Bancs)
            effective_bancs: dict[str, str] = {}
            for pkg in ("0", "1"):
                prefix = f"{pkg}/romfs/"
                for entry in nup.entries:
                    if entry.startswith(prefix) and "/Banc/" in entry and entry.endswith(".bcett.byml.zs"):
                        effective_bancs[entry[len(prefix):]] = entry

            for rel_banc, member_key in sorted(effective_bancs.items()):
                parts = rel_banc.split("/")
                if len(parts) < 3:
                    continue
                fname = parts[-1]
                stem_full = fname.removesuffix(".bcett.byml.zs")
                banc_stem = re.sub(r"_(?:Dynamic|Static)$", "", stem_full)
                try:
                    v_root = byml_codec.load(decompress(nup.read(member_key), dicts))["root"]
                except Exception:
                    continue
                m_actors_by_hash: dict[int, dict[str, Any]] = {}
                if sdir:
                    mod_f = sdir / "romfs" / rel_banc
                    if mod_f.is_file():
                        try:
                            m_root = byml_codec.load(decompress(mod_f.read_bytes(), dicts))["root"]
                            for ma in m_root.get("Actors") or []:
                                if isinstance(ma, dict) and isinstance(ma.get("Hash"), int):
                                    m_actors_by_hash[int(ma["Hash"])] = ma
                        except Exception:
                            pass

                bucket = self.actors_by_banc.setdefault(banc_stem, [])
                for va in v_root.get("Actors") or []:
                    if not isinstance(va, dict) or not isinstance(va.get("Hash"), int):
                        continue
                    h_u64 = int(va["Hash"])
                    cat = _actor_broad_category(va)
                    if not cat and h_u64 in self.hash_u64_to_check:
                        cat = check_category_from_id(self.hash_u64_to_check[h_u64])
                    if not cat:
                        continue
                    ma = m_actors_by_hash.get(h_u64, va)
                    v_gyaml = str(va.get("Gyaml") or "")
                    m_gyaml = str(ma.get("Gyaml") or v_gyaml)
                    tr_vec = ma.get("Translate") or va.get("Translate") or [0.0, 0.0, 0.0]
                    x = float(tr_vec[0]) if len(tr_vec) > 0 else 0.0
                    y = float(tr_vec[1]) if len(tr_vec) > 1 else 0.0
                    z = float(tr_vec[2]) if len(tr_vec) > 2 else 0.0
                    dyn = va.get("Dynamic") if isinstance(va.get("Dynamic"), dict) else {}
                    room = int(dyn["DefaultDungeonRoomIndex"]) if "DefaultDungeonRoomIndex" in dyn else None

                    cid = self.hash_u64_to_check.get(h_u64, "")
                    if not cid and cat == "shop":
                        slot_idx = dyn.get("ShopItemIndex")
                        folder = parts[1]
                        cand_cid = f"{folder}#shop#{v_gyaml}#{slot_idx}"
                        if cand_cid in self.checks_by_id:
                            cid = cand_cid
                    elif not cid and cat == "cow":
                        cow_spec = _match_cow_spot(parts[1], [x, y, z])
                        if cow_spec is not None:
                            cand_cid = f"cow#{cow_spec[0]}"
                            self.hash_u64_to_check.setdefault(h_u64, cand_cid)
                            if cand_cid in self.checks_by_id:
                                cid = cand_cid
                    chk = self.checks_by_id.get(cid) if cid else None
                    tmeta = self.tracking_checks.get(cid) if cid else None
                    m_dyn = ma.get("Dynamic") if isinstance(ma.get("Dynamic"), dict) else {}
                    m_drop = str(m_dyn.get("Drop__DropActor") or "")
                    is_rand = bool(
                        (chk and chk.get("randomized") is not False)
                        or m_gyaml.startswith(("Obj_Rando", "Shop_Rando", "Drop_Rando"))
                        or m_drop.startswith(("Drop_Rando", "Obj_Rando"))
                    )
                    if not is_rand and cat == "cow" and _match_cow_spot(parts[1], [x, y, z]) is None:
                        skip_reason = "decorative_cow_not_a_check"
                    else:
                        skip_reason = "" if is_rand else _infer_actor_skip_reason(rel_banc, va, cat)
                    entry_obj = ActorEntry(
                        banc_stem=banc_stem,
                        map_file=fname,
                        hash_u64=h_u64,
                        vanilla_gyaml=v_gyaml,
                        modded_gyaml=m_gyaml,
                        category=cat,
                        x=round(x, 2),
                        y=round(y, 2),
                        z=round(z, 2),
                        room=room,
                        randomized=is_rand,
                        check_id=cid,
                        check_name=str((chk or {}).get("name") or ""),
                        planned_item=str((tmeta or {}).get("item") or (tmeta or {}).get("reward") or ""),
                        skip_reason=skip_reason,
                    )
                    bucket.append(entry_obj)
                    self.actors_by_hash.setdefault(h_u64, []).append(entry_obj)
        finally:
            try:
                nup.stream.close()
            except Exception:
                pass

    def _build_shop_index(self) -> None:
        scrub_vanilla_prices = {ap: max(p for _, _, p in sites) for ap, _, sites, _ in SCRUB_GIFTS}
        scrub_opt = (
            ((self.manifest.get("settings") or {}).get("full") or {}).get("shuffle_scrubs")
            if isinstance(self.manifest, dict)
            else None
        )
        for cid, chk in self.checks_by_id.items():
            is_shop = "#shop#" in cid
            is_scrub = cid.startswith("scrub#") or (cid.startswith("ap#") and "Deku Scrub" in cid)
            if not (is_shop or is_scrub):
                continue
            tmeta = self.tracking_checks.get(cid) or {}
            is_rand = chk.get("randomized") is not False
            actor = str(tmeta.get("actor") or "")
            planned = str(tmeta.get("item") or tmeta.get("reward") or "")
            coll = tmeta.get("collection") if isinstance(tmeta.get("collection"), dict) else {}
            coll_hash = int(coll["hash"]) if coll.get("hash") else None

            slot: int | None = None
            vanilla_ware = ""
            exp_price: int | None = None
            price_src = "unknown"
            gate = ""

            if is_shop:
                parts = cid.split("#")
                vanilla_ware = parts[2] if len(parts) >= 3 else ""
                if len(parts) >= 4 and parts[3].isdigit():
                    slot = int(parts[3])
                if actor and actor in self.pouch_prices:
                    exp_price = self.pouch_prices[actor]
                    price_src = "PouchActorInfo (modded)"
                elif actor.startswith(("Shop_Rando_", "Shop_RandoOnce_")):
                    exp_price = SHOP_PRICE
                    price_src = f"SHOP_PRICE ({SHOP_PRICE})"
                elif vanilla_ware in self.pouch_prices:
                    exp_price = self.pouch_prices[vanilla_ware]
                    price_src = "PouchActorInfo (vanilla)"
                if not is_rand:
                    if cid == "Market#shop#Shop_BombBundle_01#4":
                        gate = "Requires Dodongo's Cavern cleared (SoldOutGameData)"
                    elif cid in ("Market#shop#Shop_Bottle_BlueFire#4", "KakarikoVillage#shop#Shop_Bottle_BlueFire#4"):
                        gate = "Requires Got Blue Fire (SoldOutGameData)"
            else:
                ap_name = cid.split("#", 1)[1] if "#" in cid else cid
                vanilla_ware = ap_name
                base_p = scrub_vanilla_prices.get(ap_name)
                if is_rand and scrub_opt and self.seed_id and base_p is not None:
                    try:
                        exp_price = int(scrub_price(scrub_opt, self.seed_id, {"id": cid, "price": base_p}))
                        price_src = f"scrub_price ({scrub_opt})"
                    except Exception:
                        exp_price = base_p
                        price_src = "SCRUB_GIFTS vanilla"
                elif base_p is not None:
                    exp_price = base_p
                    price_src = "SCRUB_GIFTS vanilla"

            self.shops_by_id[cid] = ShopEntry(
                check_id=cid,
                name=str(chk.get("name") or cid),
                region=str(chk.get("region") or ""),
                kind="shop" if is_shop else "scrub",
                slot=slot,
                vanilla_ware=vanilla_ware,
                actor=actor,
                planned_item=planned if is_rand else "(vanilla)",
                expected_price=exp_price,
                price_source=price_src,
                randomized=is_rand,
                collection_hash=coll_hash,
                sold_out_gate=gate,
            )

    def _run_static_audit(self) -> list[StaticAuditIssue]:
        issues: list[StaticAuditIssue] = []
        if "patch_revision" in self.manifest:
            try:
                from oot_rando.randomizer.randomizer_core import PATCH_REVISION as _CUR_PATCH_REV

                seed_rev = int(self.manifest.get("patch_revision") or 0)
                if seed_rev < _CUR_PATCH_REV:
                    issues.append(
                        StaticAuditIssue(
                            severity="LOW",
                            code="LEGACY_PATCH_REVISION",
                            check_id="",
                            check_name="(Seed RomFS Patches)",
                            region="Global",
                            detail=(
                                f"Seed was generated with patch_revision={seed_rev} (current is {_CUR_PATCH_REV}). "
                                "Generate a fresh seed to enable newer 0.12.35 RomFS patches (Goal & Ganon Boss Key modes, "
                                "Adult/Child Trade, Rupee Mania, Custom HUD Toasts, Auto-Skip Pre-marks, Bow-gated Elemental Arrows, "
                                "and Gossip Stone Stall Hints)."
                            ),
                        )
                    )
            except Exception:
                pass
        # 1) World logic sha256 check
        try:
            from oot_rando.logic.world import World

            cur_fp = World().fingerprint()
            seed_fp = self.tracking.get("logic_world_sha256")
            if seed_fp and seed_fp != cur_fp:
                issues.append(
                    StaticAuditIssue(
                        severity="MEDIUM",
                        code="LOGIC_WORLD_VERSION_DRIFT",
                        check_id="",
                        check_name="(Seed Logic Graph)",
                        region="Global",
                        detail=f"Seed logic_world_sha256 ({str(seed_fp)[:12]}…) differs from current repo World ({cur_fp[:12]}…).",
                    )
                )
        except Exception:
            pass

        for cid, chk in self.checks_by_id.items():
            if chk.get("randomized") is False:
                continue
            tmeta = self.tracking_checks.get(cid) or {}
            cname = str(chk.get("name") or cid)
            reg = str(chk.get("region") or "")

            # 2) Randomized check with logic == 'junk' and no TrackerSession.logic_location fallback
            # Skip intentional post-game / Boss Rush filler (DreamWorld, Crumbling Castle AFTER_GANONDORF pots,
            # and the child-only Haunted Wasteland crate unreachable in glitchless without reverse wasteland).
            loc = TrackerSession.logic_location(cid, tmeta)
            is_intentional_filler = (
                cid.startswith("DreamWorld#")
                or cid in AFTER_GANONDORF
                or cid == "HountedWasteland#crates#17072091790119450948"
            )
            if tmeta.get("logic") == "junk" and not loc and not is_intentional_filler:
                issues.append(
                    StaticAuditIssue(
                        severity="HIGH",
                        code="JUNK_UNMAPPED_LOGIC",
                        check_id=cid,
                        check_name=cname,
                        region=reg,
                        detail=(
                            f"Randomized check has logic='junk' and no AP location rule (item={tmeta.get('item')!r}). "
                            "Tracker marks it 'unknown' — needs KNOWN_CHEST_LOCATIONS / LABEL_LOCATIONS / KNOWN_SOURCE_LOCATIONS mapping."
                        ),
                    )
                )

            # 3) Randomized check with no save/memory collection flag
            if not tmeta.get("collection"):
                issues.append(
                    StaticAuditIssue(
                        severity="MEDIUM",
                        code="UNTRACKED_RANDOMIZED_CHECK",
                        check_id=cid,
                        check_name=cname,
                        region=reg,
                        detail=f"Randomized check has no collection flag in tracking.json (actor={tmeta.get('actor')!r}).",
                    )
                )

        # 4) Shop / Scrub prices exceeding starting Child Wallet (200)
        for cid, sh in self.shops_by_id.items():
            if not sh.randomized or sh.expected_price is None:
                continue
            if sh.expected_price > CHILD_WALLET:
                issues.append(
                    StaticAuditIssue(
                        severity="MEDIUM",
                        code="HIGH_PRICE_WALLET_CHECK",
                        check_id=cid,
                        check_name=sh.name,
                        region=sh.region,
                        detail=(
                            f"Price {sh.expected_price} rupees exceeds Child Wallet ({CHILD_WALLET}); "
                            "verify logic requires Progressive Wallet."
                        ),
                    )
                )

        # 5) ImpShot profile / companion overlay sync audit (strictly read-only)
        if self.seed_dir and self.seed_dir.parent.name.lower() == "mods":
            profile_dir = self.seed_dir.parent.parent
            prof_p = profile_dir / "profile.json"
            bstate_p = profile_dir / "mods" / "impshot-companion" / "src" / "bridge_state.json"
            prof_doc: dict[str, Any] = {}
            if prof_p.is_file():
                try:
                    raw_prof = json.loads(prof_p.read_text(encoding="utf-8"))
                    if isinstance(raw_prof, dict):
                        prof_doc = raw_prof
                except Exception:
                    prof_doc = {}
            expected_label = str(
                (prof_doc.get("impshot") or {}).get("adventure_name")
                or self.manifest.get("name")
                or ""
            ).strip()
            if bstate_p.is_file() and expected_label:
                try:
                    bdoc = json.loads(bstate_p.read_text(encoding="utf-8"))
                    b_label = str(((bdoc.get("tracker") or {}).get("seed_label")) or "").strip()
                    if b_label and b_label.casefold() != expected_label.casefold():
                        issues.append(
                            StaticAuditIssue(
                                severity="MEDIUM",
                                code="STALE_BRIDGE_SEED_LABEL",
                                check_id="",
                                check_name="(Companion Bridge State)",
                                region="Global",
                                detail=(
                                    f"impshot-companion bridge_state.json has tracker.seed_label={b_label!r} "
                                    f"while active profile adventure is {expected_label!r}."
                                ),
                            )
                        )
                except Exception:
                    pass
            overlay_cfg = prof_doc.get("overlay") if isinstance(prof_doc.get("overlay"), dict) else {}
            if overlay_cfg.get("ignore_low_priority_rupees"):
                rupee_checks = sum(
                    1
                    for cid, chk in self.checks_by_id.items()
                    if chk.get("randomized") is not False
                    and str((self.tracking_checks.get(cid) or {}).get("item") or "").strip() in _RUPEE_ITEM_VALUES
                )
                if rupee_checks > 0:
                    issues.append(
                        StaticAuditIssue(
                            severity="INFO",
                            code="OVERLAY_RUPEE_FILTER_ACTIVE",
                            check_id="",
                            check_name="(Overlay Rupee Filter)",
                            region="Global",
                            detail=(
                                f"ImpShot overlay has ignore_low_priority_rupees=True ({rupee_checks} randomized checks "
                                "in this seed hold filler Rupees). Visible shop/freestanding rupee checks are hidden on the overlay."
                            ),
                        )
                    )
            settings_doc = self.manifest.get("settings") if isinstance(self.manifest.get("settings"), dict) else {}
            skips_doc = self.manifest.get("skips") if isinstance(self.manifest.get("skips"), dict) else {}
            toasts_wanted = settings_doc.get("in_game_toasts", True) is not False
            if toasts_wanted and prof_p.is_file():
                if not skips_doc.get("item_toasts"):
                    issues.append(
                        StaticAuditIssue(
                            severity="LOW",
                            code="TOASTS_PATCH_MISSING",
                            check_id="",
                            check_name="(In-Game Item Toasts)",
                            region="Global",
                            detail=(
                                "Seed manifest has in_game_toasts enabled but skips.item_toasts is missing; "
                                "regenerate seed to restore non-blocking HUD toast patches."
                            ),
                        )
                    )
                comp_dir = profile_dir / "mods" / "impshot-companion"
                if not comp_dir.is_dir():
                    issues.append(
                        StaticAuditIssue(
                            severity="MEDIUM",
                            code="TOASTS_COMPANION_MISSING",
                            check_id="",
                            check_name="(Longshot 4.0.0 Companion Mod)",
                            region="Global",
                            detail=(
                                f"Longshot 4.0.0 profile {profile_dir.name!r} is missing mods/impshot-companion; "
                                "custom HUD toasts require the companion mod to be staged and enabled."
                            ),
                        )
                    )
        return issues

    def sync_upgraded_tracking(self, tracker: TrackerSession | None) -> None:
        """Sync in-memory logic upgrades applied by ``TrackerSession`` / ``logic_upgrader``."""
        if tracker is None:
            return
        meta = getattr(tracker, "metadata", None)
        if not isinstance(meta, dict):
            return
        upgraded = meta.get("checks")
        if isinstance(upgraded, dict) and upgraded:
            for cid, urow in upgraded.items():
                if isinstance(urow, dict):
                    self.tracking_checks[cid] = dict(urow)
            if self.seed_dir and self.seed_dir.is_dir():
                self.static_issues = self._run_static_audit()


def candidate_seed_directories() -> list[Path]:
    """Find likely installed seed / Merged_Zelda_Rando folders across Linux & Windows."""
    roots: list[Path] = []
    home = Path.home()
    roots.extend(
        [
            home / ".local" / "share" / "impshot" / "profiles",
            home / ".local" / "share" / "impshot" / "randomizer",
            home / ".local" / "share" / "impshot" / "midna",
            home / ".local" / "share" / "longshot" / "profiles",
            home / ".local" / "share" / "longshot",
            home / ".local" / "share" / "Longshot",
            home / ".local" / "share" / "hookshot",
            home / ".local" / "share" / "Hookshot",
        ]
    )
    for env_var in ("LOCALAPPDATA", "APPDATA"):
        raw = os.environ.get(env_var)
        if raw:
            p = Path(raw)
            roots.extend(
                [
                    p / "impshot" / "profiles",
                    p / "ImpShotLauncher" / "profiles",
                    p / "Longshot",
                    p / "Hookshot",
                    p / "oot-randomizer",
                ]
            )
    # Sibling Storage folders (dev setups)
    cwd = Path.cwd().resolve()
    for anc in (cwd, *cwd.parents[:3]):
        for sub in ("Longshot", "OoT-Randomizer-linux", "OoT-Randomizer-windows"):
            cand = anc / sub
            if cand.is_dir():
                roots.append(cand)

    found: list[Path] = []
    seen: set[Path] = set()
    for r in roots:
        if not r.is_dir():
            continue
        for depth_glob in ("*/mods/*", "stable/*/mods/*", "Parties/*", "Parties/*/midna_merged/*", "mods/*", "data/seeds*/*"):
            for p in r.glob(depth_glob):
                if p.name.startswith(".") or p.name.endswith((".building", ".staging", ".tmp", ".bak", ".old")):
                    continue
                if (
                    p.is_dir()
                    and (p / "manifest.json").is_file()
                    and (p / "tracking.json").is_file()
                    and (p / "checks.json").is_file()
                ):
                    rp = p.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        found.append(rp)
    found.sort(key=lambda p: (p / "tracking.json").stat().st_mtime, reverse=True)
    return found


def candidate_nup_paths() -> list[Path]:
    """Find likely local `.nup` game archives from env, ImpShot profiles, or OoTR settings."""
    out: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        if p.is_file() and p.suffix.lower() == ".nup":
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                out.append(rp)

    env_nup = os.environ.get("OOT_NUP")
    if env_nup:
        _add(Path(env_nup))

    home = Path.home()
    cfg_candidates = [
        home / ".local" / "share" / "impshot" / "launcher" / "launcher-settings.json",
        *home.glob(".local/share/impshot/profiles/*/profile.json"),
        home / ".config" / "oot-randomizer" / "settings.json",
        home / ".local" / "share" / "oot-randomizer" / "settings.json",
    ]
    for env_var in ("LOCALAPPDATA", "APPDATA"):
        raw = os.environ.get(env_var)
        if raw:
            base = Path(raw)
            cfg_candidates.append(base / "ImpShotLauncher" / "launcher-settings.json")
            cfg_candidates.extend(base.glob("ImpShotLauncher/profiles/*/profile.json"))
            cfg_candidates.extend(base.glob("impshot/profiles/*/profile.json"))
            cfg_candidates.append(base / "oot-randomizer" / "settings.json")

    for cfg in cfg_candidates:
        if not cfg.is_file():
            continue
        try:
            txt = cfg.read_text(encoding="utf-8", errors="ignore")
            for m in re.findall(r'[^"\r\n]+\.nup', txt):
                _add(Path(m))
        except Exception:
            pass

    cwd = Path.cwd().resolve()
    for anc in (cwd, *cwd.parents[:3]):
        for p in anc.glob("*/*.nup"):
            _add(p)
        for p in anc.glob("*.nup"):
            _add(p)
    return out


def discover_active_context(live: LiveGameData | None = None) -> tuple[Path | None, Path | None, str]:
    """Auto-discover `(seed_dir, nup_path, note)` matching the running game's `seed_marker` if live."""
    nup = next(iter(candidate_nup_paths()), None)
    seeds = candidate_seed_directories()
    live_bools: dict[int, bool] | None = None
    if live is not None:
        try:
            snap = live.snapshot()
            live_bools = snap.get("bool") or {}
        except Exception:
            live_bools = None

    if live_bools:
        for sdir in seeds:
            try:
                tr = json.loads((sdir / "tracking.json").read_text(encoding="utf-8"))
                meta = tr.get("tracker") if isinstance(tr.get("tracker"), dict) else tr
                marker = meta.get("seed_marker")
                if marker is not None and live_bools.get(int(marker)) is True:
                    return sdir, nup, f"Matched running game seed_marker={marker} -> {sdir.name}"
            except Exception:
                continue
    if seeds:
        return seeds[0], nup, f"Selected most recent seed folder -> {seeds[0].name}"
    return None, nup, "No seed folder auto-detected yet (browse to a seed folder or launch a randomized game)."


def _open_lenient_tracker_session(seed_dir: Path, live: LiveGameData | None, manual_dir: Path) -> TrackerSession:
    """Instantiate `TrackerSession` without failing on Midna-merged file hash modifications."""
    orig_read = auto_tracker.read_artifact

    def _lenient_read(directory: Path | str) -> tuple[dict[str, Any], dict[str, Any]]:
        p = Path(directory)
        mf = json.loads((p / "manifest.json").read_text(encoding="utf-8")) if (p / "manifest.json").is_file() else {"seed_id": p.name, "tracking": True}
        cat = json.loads((p / "checks.json").read_text(encoding="utf-8")) if (p / "checks.json").is_file() else {"checks": []}
        return mf, cat

    auto_tracker.read_artifact = _lenient_read
    try:
        return TrackerSession(seed_dir, slot="logic_debugger", save_path="", live=live, manual_directory=manual_dir)
    finally:
        auto_tracker.read_artifact = orig_read


class LogicDebuggerEngine:
    """Stateful polling engine that diffs live Longshot RAM and detects randomizer logic bugs."""

    def __init__(
        self,
        seed_dir: Path | None = None,
        nup_path: Path | None = None,
        *,
        live: LiveGameData | None = None,
        event_state: LiveEventState | None = None,
        log_dir: Path | None = None,
    ) -> None:
        self.live = live if live is not None else LiveGameData()
        self.event_state = event_state if event_state is not None else LiveEventState()
        base_logs = Path(log_dir) if log_dir else default_debugger_log_dir()
        base_logs.mkdir(parents=True, exist_ok=True)
        self.log_dir = base_logs
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.session_jsonl_path = self.log_dir / f"session_{stamp}.jsonl"
        self._manual_tmp = self.log_dir / "_scratch_manual"
        self._manual_tmp.mkdir(parents=True, exist_ok=True)

        self.index = WorldDebugIndex(seed_dir=seed_dir, nup_path=nup_path)
        self.tracker: TrackerSession | None = None
        if seed_dir and Path(seed_dir).is_dir() and (Path(seed_dir) / "tracking.json").is_file():
            try:
                self.tracker = _open_lenient_tracker_session(Path(seed_dir), self.live, self._manual_tmp)
                self.index.sync_upgraded_tracking(self.tracker)
            except Exception as exc:
                self.tracker = None
                self._emit_init_error = str(exc)
        else:
            self._emit_init_error = ""

        self.events: list[DebugEvent] = []
        self.anomalies: list[LogicAnomaly] = []
        self.raw_flag_changes: list[dict[str, Any]] = []
        self._seq = 0

        # Previous tick state
        self.connected = False
        self.status_text = "Waiting for Longshot / Hookshot process..."
        self.event_playing = False
        self.current_area = ""
        self.current_banc = ""
        self.current_age = ""
        self.current_pos: tuple[float, float, float] | None = None
        self.current_rupees: int = 0
        self.wallet_cap: int = CHILD_WALLET
        self.current_inventory: dict[str, int] = {}
        self.forging_progress: dict[str, Any] = {}
        self.parked_arrows: list[str] = []
        self.last_check_states: dict[str, dict[str, Any]] = {}
        self._prev_snap: dict[str, Any] | None = None
        self._baseline_snap: dict[str, Any] | None = None

        # Counters
        self.pots_broken_count = 0
        self.crates_env_broken_count = 0
        self.checks_collected_count = 0
        self.shop_purchases_count = 0
        self._last_rebind_scan_ts: float = 0.0
        self._cached_marker_dirs: dict[int, Path] = {}
        self._warned_seed_mismatch: bool = False
        self._warned_bombchu_no_bag: bool = False
        self.extra_candidate_seeds: list[Path] = []
        # Delayed shop payment / vanilla purchase correlation (OoT Remake deducts Rupees ~0.5-3.5s after shop flag)
        self._pending_shop_purchase: dict[str, Any] | None = None
        self._recent_inventory_gain: tuple[float, str, list[str]] | None = None
        # Multi-prize minigame auto-win chain tracker: group_key -> (ts_mono, banc, first_cid)
        self._recent_minigame_wins: dict[str, tuple[float, str, str]] = {}

        if getattr(self, "_emit_init_error", ""):
            self._record_event(
                kind="SYSTEM",
                severity="WARN",
                summary=f"TrackerSession init note: {self._emit_init_error}",
            )

    def _seed_options(self) -> dict[str, Any]:
        opts: dict[str, Any] = {}
        if isinstance(self.index.manifest, dict):
            opts.update(self.index.manifest.get("options") or {})
            full = (self.index.manifest.get("settings") or {}).get("full") or {}
            if isinstance(full, dict):
                opts.update(full)
        return opts

    def reload_context(self, seed_dir: Path | None, nup_path: Path | None) -> None:
        self.index = WorldDebugIndex(seed_dir=seed_dir, nup_path=nup_path)
        self.tracker = None
        if seed_dir and Path(seed_dir).is_dir() and (Path(seed_dir) / "tracking.json").is_file():
            self.tracker = _open_lenient_tracker_session(Path(seed_dir), self.live, self._manual_tmp)
            self.index.sync_upgraded_tracking(self.tracker)
        self._prev_snap = None
        self.last_check_states = {}
        self._recent_minigame_wins.clear()
        self._warned_seed_mismatch = False
        self._warned_bombchu_no_bag = False
        self._record_event(
            kind="SYSTEM",
            severity="INFO",
            summary=(
                f"Loaded context: seed={Path(seed_dir).name if seed_dir else 'None'}, "
                f"nup={Path(nup_path).name if nup_path else 'None'} "
                f"({len(self.index.checks_by_id)} checks, {sum(len(v) for v in self.index.actors_by_banc.values())} Banc actors, "
                f"{len(self.index.static_issues)} static audit notes)"
            ),
        )

    def _maybe_rebind_active_seed(self, bools_map: dict[int, Any], *, allow_disk_scan: bool) -> bool:
        """If the currently loaded seed's `seed_marker` is not active in RAM, switch to any candidate seed whose marker IS True."""
        if not bools_map:
            return False
        if self.index.seed_marker is not None and bools_map.get(int(self.index.seed_marker)) is True:
            self._warned_seed_mismatch = False
            return False

        now = time.monotonic()
        if not self._cached_marker_dirs or (now - self._last_rebind_scan_ts) >= 3.0:
            self._last_rebind_scan_ts = now
            cands = list(self.extra_candidate_seeds)
            if allow_disk_scan:
                cands.extend(candidate_seed_directories())
            marker_map: dict[int, Path] = {}
            for sdir in cands:
                try:
                    tr_p = Path(sdir) / "tracking.json"
                    if not tr_p.is_file():
                        continue
                    raw = json.loads(tr_p.read_text(encoding="utf-8"))
                    meta = raw.get("tracker") if isinstance(raw.get("tracker"), dict) else raw
                    m = meta.get("seed_marker")
                    if m is not None and int(m) not in marker_map:
                        marker_map[int(m)] = Path(sdir).resolve()
                except Exception:
                    continue
            self._cached_marker_dirs = marker_map

        for marker, sdir in self._cached_marker_dirs.items():
            if bools_map.get(marker) is True:
                cur_resolved = self.index.seed_dir.resolve() if self.index.seed_dir else None
                if cur_resolved != sdir:
                    nup_p = self.index.nup_path or (next(iter(candidate_nup_paths()), None) if allow_disk_scan else None)
                    self.reload_context(sdir, nup_p)
                    self._record_event(
                        kind="SYSTEM",
                        severity="OK",
                        summary=f"Auto-bound to active save seed {self.index.seed_id[:16]} ({sdir}) via seed_marker={marker}",
                    )
                    return True
        return False

    def _sync_counters_from_states(self, cur_states: dict[str, dict[str, Any]], label: str) -> int:
        done_n = sum(1 for st in cur_states.values() if st.get("completed"))
        self.checks_collected_count = done_n
        self.pots_broken_count = sum(1 for cid, st in cur_states.items() if st.get("completed") and "#pots#" in cid)
        self.crates_env_broken_count = sum(
            1
            for cid, st in cur_states.items()
            if st.get("completed") and check_category_from_id(cid) in ("crates", "rocks", "bushes", "beehives", "trees")
        )
        self.shop_purchases_count = sum(
            1 for cid, st in cur_states.items() if st.get("completed") and check_category_from_id(cid) in ("shop", "scrub")
        )
        for cid, sh in self.index.shops_by_id.items():
            if cur_states.get(cid, {}).get("completed") and not sh.purchased_at:
                sh.purchased_at = label
        return done_n

    def add_user_note(self, note_text: str) -> DebugEvent:
        clean = note_text.strip() or "(Bookmark)"
        return self._record_event(
            kind="NOTE",
            severity="INFO",
            summary=f"[DEV NOTE] {clean}",
            details={
                "note": clean,
                "inventory": dict(self.current_inventory),
                "rupees": self.current_rupees,
                "wallet_cap": self.wallet_cap,
            },
        )

    def pin_flag_baseline(self) -> int:
        if self._prev_snap is None:
            return 0
        self._baseline_snap = {
            "bool": dict(self._prev_snap.get("bool") or {}),
            "bool64": dict(self._prev_snap.get("bool64") or {}),
            "int": dict(self._prev_snap.get("int") or {}),
            "enum": dict(self._prev_snap.get("enum") or {}),
        }
        return len(self._baseline_snap["bool"]) + len(self._baseline_snap["bool64"])

    def diff_since_baseline(self) -> list[dict[str, Any]]:
        if not self._baseline_snap or not self._prev_snap:
            return []
        rows: list[dict[str, Any]] = []
        for table_name in ("bool", "bool64", "int", "enum"):
            before_map = self._baseline_snap.get(table_name) or {}
            now_map = self._prev_snap.get(table_name) or {}
            for k, v in now_map.items():
                if before_map.get(k) != v:
                    fname = self.index.flag_names.get(int(k), "")
                    if any(tok in fname for tok in _NOISY_SCALAR_STRINGS):
                        continue
                    actor_info = ""
                    if table_name == "bool64" and int(k) in self.index.actors_by_hash:
                        ae = self.index.actors_by_hash[int(k)][0]
                        actor_info = f"{ae.vanilla_gyaml} @ {ae.banc_stem} ({ae.x}, {ae.y}, {ae.z})"
                    rows.append(
                        {
                            "table": table_name,
                            "hash": str(k),
                            "hex": hex(int(k)),
                            "name": fname or actor_info or "<unknown>",
                            "before": before_map.get(k),
                            "after": v,
                        }
                    )
        return rows

    def _record_event(
        self,
        *,
        kind: str,
        severity: str,
        summary: str,
        check_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> DebugEvent:
        self._seq += 1
        ev = DebugEvent(
            seq=self._seq,
            timestamp=_utc_iso(),
            hms=_local_hms(),
            kind=kind,
            severity=severity,
            area=self.current_area,
            banc=self.current_banc,
            age=self.current_age,
            pos=self.current_pos,
            summary=summary,
            check_id=check_id,
            details=details or {},
        )
        self.events.append(ev)
        try:
            with self.session_jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev.to_dict(), ensure_ascii=False) + "\n")
        except OSError:
            pass
        return ev

    def poll_once(self, snapshot_override: dict[str, Any] | None = None) -> list[DebugEvent]:
        """Poll running Longshot memory (or `snapshot_override` in unit tests) and return newly emitted events."""
        start_idx = len(self.events)
        try:
            snap = snapshot_override if snapshot_override is not None else self.live.snapshot()
        except LiveUnavailable as exc:
            if self.connected:
                self.connected = False
                self._prev_snap = None
                self.last_check_states = {}
                self._pending_shop_purchase = None
                self._recent_inventory_gain = None
                self._recent_minigame_wins.clear()
                with_close = getattr(self.live, "close", None)
                if callable(with_close) and "cannot read" in str(exc):
                    try:
                        with_close()
                    except Exception:
                        pass
                self._record_event(kind="SYSTEM", severity="WARN", summary=f"Disconnected from game memory: {exc}")
            self.status_text = f"Disconnected: {exc}"
            return self.events[start_idx:]
        except Exception as exc:
            self._record_event(kind="SYSTEM", severity="WARN", summary=f"Memory snapshot read error: {exc}")
            return self.events[start_idx:]

        try:
            hos_ev = snap.get("hos_game", {}).get("event") if isinstance(snap.get("hos_game"), dict) else None
            if isinstance(hos_ev, bool):
                self.event_playing = hos_ev
            else:
                self.event_playing = False if snapshot_override is not None else bool(self.event_state.playing())
        except LiveUnavailable:
            self.event_playing = False

        was_connected = self.connected
        self.connected = True

        strings_map = dict(snap.get("strings") or {})
        vectors_map = dict(snap.get("vectors") or {})
        ints_map = dict(snap.get("int") or {})
        hos_game = snap.get("hos_game") if isinstance(snap.get("hos_game"), dict) else None
        if hos_game:
            if not strings_map.get(CURRENT_BANC_STR_HASH) and hos_game.get("map"):
                strings_map[CURRENT_BANC_STR_HASH] = str(hos_game["map"])
            if not strings_map.get(CURRENT_BGM_STR_HASH) and hos_game.get("music"):
                strings_map[CURRENT_BGM_STR_HASH] = str(hos_game["music"])
            if not vectors_map.get(auto_tracker.PLAYER_CURRENT_POS_VEC_HASH) and isinstance(hos_game.get("pos"), (list, tuple)) and len(hos_game["pos"]) == 3:
                vectors_map[auto_tracker.PLAYER_CURRENT_POS_VEC_HASH] = tuple(float(c) for c in hos_game["pos"])
        bools_map = snap.get("bool") or {}
        bool64_map = snap.get("bool64") or {}

        # Auto-rebind if launched at Title Screen before a save file's seed_marker became True in RAM
        rebound = self._maybe_rebind_active_seed(bools_map, allow_disk_scan=(snapshot_override is None))
        seed_active = (self.index.seed_marker is None) or (bools_map.get(int(self.index.seed_marker)) is True)

        new_area, new_banc = resolve_current_area(strings_map, prev_area=self.current_area, vectors_map=vectors_map)
        new_age = played_age(snap) or self.current_age or ""
        new_pos = _extract_player_pos(vectors_map)
        new_rupees = max(0, int(ints_map.get(RUPEE_INT_HASH, 0) or 0))

        prev = self._prev_snap
        prev_rupees = self.current_rupees if prev is not None else new_rupees
        rupee_delta = new_rupees - prev_rupees

        # Capture PRE-COLLECTION logic states from previous tick so newly obtained items cannot mask an out-of-logic collection
        pre_states = dict(self.last_check_states)
        pre_inventory = dict(self.current_inventory)
        pre_wallet_cap = self.wallet_cap

        self.current_area = new_area
        self.current_banc = new_banc
        self.current_age = new_age
        self.current_pos = new_pos
        self.current_rupees = new_rupees

        # Refresh TrackerSession & current inventory
        cur_states: dict[str, dict[str, Any]] = {}
        cur_inv: dict[str, int] = {}
        if self.tracker is not None and seed_active:
            if snapshot_override is not None:
                # Direct evaluation for deterministic unit testing
                auto_done = {
                    gid
                    for gid, row in self.index.tracking_checks.items()
                    if row.get("collection") and TrackerSession._collected(row["collection"], snap, self.tracker.metadata) is True
                }
                access = self.tracker._availability(snap, self.tracker.metadata)
                inv_c, inv_k, _ = resolve_snapshot_inventory(
                    snap,
                    self.tracker.metadata,
                    self.tracker.manifest,
                    automatic_checks=auto_done,
                    manual_checked=set(),
                    tracked_items=self.tracker.tracked_items(),
                )
                with self.tracker._lock:
                    self.tracker._automatic = auto_done
                    self.tracker._access = access
                    self.tracker._inventory = (inv_c, inv_k)
                    self.tracker.game_age = new_age
            else:
                self.tracker.refresh()
            inv_ret = self.tracker.inventory()
            counts = inv_ret[0]
            cur_inv = {k: int(v) for k, v in counts.items() if int(v) > 0 and not is_trap_check(k)}
            for cid in self.index.checks_by_id:
                cur_states[cid] = self.tracker.check_state(cid)
        elif self.index.tracking:
            inv_c, _, _ = resolve_snapshot_inventory(snap, self.index.tracking, self.index.manifest)
            cur_inv = {k: int(v) for k, v in inv_c.items() if int(v) > 0 and not is_trap_check(k)}

        wallet_lvl = int(cur_inv.get("Progressive Wallet", 0))
        self.wallet_cap = wallet_capacity_for_level(wallet_lvl)
        self.current_inventory = cur_inv
        self.forging_progress = resolve_forging_progress(snap, options=self._seed_options(), counts=cur_inv)
        has_bow_now = (
            int(cur_inv.get("Bow", 0)) > 0
            or bool(bools_map.get(0x69EC28BE))
            or int(ints_map.get(0x938D56BF, 0) or 0) > 0
        )
        self.parked_arrows = (
            []
            if has_bow_now
            else [
                label
                for label, h_held, h_key in (
                    ("Fire Arrows", 0x936068B2, 0xD9561910),
                    ("Ice Arrows", 0x415BEBBE, 0xE0057EF6),
                    ("Light Arrows", 0x5DC7055D, 0xC9FD4A75),
                )
                if bools_map.get(h_held) is True or bools_map.get(h_key) is True
            ]
        )
        self.last_check_states = cur_states

        pos_str = f"({new_pos[0]:.1f}, {new_pos[1]:.1f}, {new_pos[2]:.1f})" if new_pos else "(?, ?, ?)"
        seed_warn_badge = "" if (seed_active or not new_banc) else " · ⚠ SEED MISMATCH (click Auto-Detect / Pick Seed)"
        self.status_text = (
            f"Connected · {new_area or new_banc or 'Title/Loading'} "
            f"[{new_age or '?'}] · Pos {pos_str} · {new_rupees}/{self.wallet_cap} Rupees{seed_warn_badge}"
        )
        if new_banc and not seed_active and not self._warned_seed_mismatch:
            self._warned_seed_mismatch = True
            self._record_event(
                kind="SYSTEM",
                severity="WARN",
                summary=(
                    f"Active game save in {new_area or new_banc} does not match loaded seed_marker={self.index.seed_marker}. "
                    "Click 'Pick Seed Folder…' to select your active seed so logic states evaluate accurately."
                ),
            )
        has_chu_isget = any(bools_map.get(h) is True for h in BOMBCHU_ISGET_HASHES)
        chu_stock = int(ints_map.get(BOMBCHU_STOCK_INT_HASH, 0) or 0)
        if has_chu_isget and int(cur_inv.get("Bomb Bag", 0)) < 1 and chu_stock <= 0 and not self._warned_bombchu_no_bag:
            self._warned_bombchu_no_bag = True
            self._record_event(
                kind="SYSTEM",
                severity="INFO",
                summary=(
                    "Bombchus obtained without a Bomb Bag (PouchData.Item_Bombchu.StockNum=0): "
                    "Bombchus are unusable without a Bomb Bag and are NOT counted as explosives in logic."
                ),
                details={"bomb_bag": 0, "bombchu_stock": chu_stock},
            )

        # Initial baseline tick (or post-rebind baseline): establish state without flooding historical save flags
        if prev is None:
            done_n = self._sync_counters_from_states(cur_states, "(prior to attach)")
            self._prev_snap = self._slim_copy(snap)
            if not was_connected or rebound:
                self._record_event(
                    kind="SYSTEM",
                    severity="OK",
                    summary=(
                        f"Attached to live memory in {new_area or new_banc or 'Title/File Select'} ({new_age or 'unknown age'}) — "
                        f"{done_n}/{len(cur_states)} seed checks already completed."
                    ),
                )
            return self.events[start_idx:]

        # 1) Zone / Area / Age transition
        prev_banc = str((prev.get("strings") or {}).get(CURRENT_BANC_STR_HASH) or "").strip()
        prev_area, _ = resolve_current_area(prev.get("strings") or {}, prev_area="", vectors_map=prev.get("vectors") or {})
        prev_age = played_age(prev) or ""
        if (new_banc and new_banc != prev_banc) or (new_area and new_area != prev_area) or (new_age and new_age != prev_age):
            self._record_event(
                kind="ZONE",
                severity="INFO",
                summary=f"Zone/State -> {new_area or new_banc} (banc={new_banc or '—'}, age={new_age or '—'}) at {pos_str}",
                details={"prev_banc": prev_banc, "new_banc": new_banc, "prev_area": prev_area, "new_area": new_area, "age": new_age},
            )

        # 2) Detect newly flipped check flags (bool and bool64)
        prev_bools = prev.get("bool") or {}
        prev_bool64 = prev.get("bool64") or {}
        newly_completed_cids: list[str] = []
        seen_cids: set[str] = set()

        for h, val in bools_map.items():
            if val is True and prev_bools.get(h) is not True:
                for cid in self.index.bool_to_checks.get(int(h), ()):
                    if cid not in seen_cids:
                        seen_cids.add(cid)
                        newly_completed_cids.append(cid)

        for h64, val64 in bool64_map.items():
            if val64 is True and prev_bool64.get(h64) is not True:
                for cid in self.index.bool64_to_checks.get(int(h64), ()):
                    if cid not in seen_cids:
                        seen_cids.add(cid)
                        newly_completed_cids.append(cid)

        # Guard against Title Screen / Save-Slot load bursts (e.g. prev_banc == "" -> gameplay map, or >10 checks in 1 tick)
        is_save_load_burst = (not prev_banc and bool(new_banc) and len(newly_completed_cids) > 1) or len(newly_completed_cids) > 10
        if is_save_load_burst:
            if cur_states:
                done_n = self._sync_counters_from_states(cur_states, "(prior to save load)")
            else:
                done_n = len(newly_completed_cids)
            self._record_event(
                kind="SYSTEM",
                severity="INFO",
                summary=(
                    f"[SAVE LOAD SYNC] Synced {len(newly_completed_cids)} completed save flags on entry to "
                    f"{new_area or new_banc} ({done_n} total seed checks completed) — suppressed false-positive burst."
                ),
            )
            self._prev_snap = self._slim_copy(snap)
            return self.events[start_idx:]

        # Compute live inventory deltas upfront so check/shop events & anomalies can list exact gained items
        tick_inv_deltas: dict[str, tuple[int, int]] = {}
        if pre_inventory != cur_inv:
            for k in sorted(set(pre_inventory) | set(cur_inv)):
                if k in ("CurrentLife", "CurrentMP", "Rupees"):
                    continue
                b_val = int(pre_inventory.get(k, 0))
                a_val = int(cur_inv.get(k, 0))
                if b_val != a_val:
                    tick_inv_deltas[k] = (b_val, a_val)
        tick_gained_items = [f"{k} ({b}->{a})" for k, (b, a) in tick_inv_deltas.items() if a > b]
        now_mono = time.monotonic()
        if tick_gained_items:
            self._recent_inventory_gain = (now_mono, new_banc, tick_gained_items)

        # Process each newly collected check + run passive logic verification!
        shop_spend_claimed = False
        for cid in newly_completed_cids:
            chk = self.index.checks_by_id.get(cid) or {"id": cid, "name": cid, "region": self.current_area}
            tmeta = self.index.tracking_checks.get(cid) or {}
            if chk.get("randomized") is False:
                continue
            cname = str(chk.get("name") or cid)
            reg = str(chk.get("region") or self.current_area)
            cat = check_category_from_id(cid, chk)
            planned_item = str(tmeta.get("item") or tmeta.get("reward") or "")
            modded_actor = str(tmeta.get("actor") or "")
            is_trap = is_trap_check(planned_item, modded_actor, str(tmeta.get("reward") or ""))
            check_gained_items = [] if is_trap else tick_gained_items
            pre_st = pre_states.get(cid) or cur_states.get(cid) or {}
            pre_acc = str(pre_st.get("access") or "unknown") if seed_active else "seed_mismatch"
            avail_ages = list(pre_st.get("available_ages") or ())
            logic_mode = str(tmeta.get("logic") or "unknown")
            logic_loc = str(TrackerSession.logic_location(cid, tmeta) or tmeta.get("location") or "")
            missing_souls = list(pre_st.get("missing_souls") or ())
            mg_note, mg_suppress_blocked = self._minigame_auto_win_status(cid, pre_acc, pre_states, now_mono)

            self.checks_collected_count += 1
            if cat == "pots":
                self.pots_broken_count += 1
                ev_kind = "POT"
            elif cat in ("crates", "rocks", "bushes", "beehives", "trees"):
                self.crates_env_broken_count += 1
                ev_kind = "CRATE" if cat == "crates" else "ENV"
            elif cat in ("shop", "scrub"):
                self.shop_purchases_count += 1
                ev_kind = "SHOP"
            else:
                ev_kind = "CHECK"

            observed_paid: int | None = None
            exp_price: int | None = None
            vanilla_expected = ""
            sh_entry = self.index.shops_by_id.get(cid)
            if sh_entry is not None:
                exp_price = sh_entry.expected_price
                vanilla_expected = format_vanilla_ware(sh_entry.vanilla_ware, sh_entry.slot, sh_entry.sold_out_gate)
            elif "#" in cid:
                parts_cid = cid.split("#")
                if len(parts_cid) >= 3 and not parts_cid[2].isdigit():
                    vanilla_expected = parts_cid[2]

            if cat in ("shop", "scrub"):
                if rupee_delta < 0:
                    shop_spend_claimed = True
                    net_spent = -rupee_delta
                    rebate = _RUPEE_ITEM_VALUES.get(planned_item, 0)
                    observed_paid = net_spent + rebate if rebate and (exp_price is None or net_spent != exp_price) else net_spent
                    self._pending_shop_purchase = None
                else:
                    observed_paid = 0
                    self._pending_shop_purchase = {
                        "ts": now_mono,
                        "cid": cid,
                        "cname": cname,
                        "region": reg,
                        "cat": cat,
                        "banc": new_banc,
                        "planned_item": planned_item,
                        "modded_actor": modded_actor,
                        "vanilla_expected": vanilla_expected,
                        "inventory_gained": list(tick_gained_items),
                        "exp_price": exp_price,
                        "rupees_at_buy": new_rupees,
                        "pre_wallet_cap": pre_wallet_cap,
                        "pre_inv": dict(pre_inventory),
                        "pre_acc": pre_acc,
                        "avail_ages": list(avail_ages),
                        "logic_mode": logic_mode,
                        "logic_loc": logic_loc,
                        "missing_souls": list(missing_souls),
                    }
                if sh_entry is not None:
                    if observed_paid and observed_paid > 0:
                        sh_entry.observed_paid = observed_paid
                    sh_entry.purchased_at = _local_hms()

            sev = "OK"
            if pre_acc == "blocked" and not mg_suppress_blocked:
                sev = "CRITICAL"
            elif pre_acc in ("unknown", "seed_mismatch"):
                sev = "WARN"

            if is_trap:
                purchased_desc = f"[TRAP] {planned_item or 'Ice Trap'} (fake — not added to inventory)"
            else:
                purchased_desc = planned_item or (", ".join(check_gained_items) if check_gained_items else "reward")
            vanilla_tag = f" | vanilla={vanilla_expected}" if vanilla_expected else ""
            price_tag = ""
            if cat in ("shop", "scrub"):
                paid_lbl = f"{observed_paid}r" if (observed_paid and observed_paid > 0) else "pending"
                price_tag = f" | paid={paid_lbl} (expected={exp_price if exp_price is not None else '?'}r){vanilla_tag}"
            mg_tag = f" | [MINIGAME AUTO-WIN: {mg_note}]" if mg_note else ""
            expected_rupees = _RUPEE_ITEM_VALUES.get(planned_item, 0)
            wallet_cap_tag = ""
            if (
                expected_rupees > 0
                and cat not in ("shop", "scrub")
                and new_rupees >= pre_wallet_cap
                and 0 <= rupee_delta < expected_rupees
            ):
                wallet_cap_tag = f" | [WALLET-CAPPED: +{rupee_delta}r of +{expected_rupees}r @ {pre_wallet_cap}r cap]"
            logic_lbl = "available (minigame auto-win)" if mg_suppress_blocked else pre_acc

            self._record_event(
                kind=ev_kind,
                severity=sev,
                check_id=cid,
                summary=(
                    f"[{cat.upper()}] {cname} ({reg}) -> {purchased_desc} "
                    f"| logic={logic_lbl} ages={avail_ages or ['?']}{price_tag}{mg_tag}{wallet_cap_tag}"
                ),
                details={
                    "check_id": cid,
                    "name": cname,
                    "region": reg,
                    "category": cat,
                    "planned_item": planned_item,
                    "is_trap": is_trap,
                    "minigame_auto_win": mg_note,
                    "modded_actor": modded_actor,
                    "vanilla_expected": vanilla_expected,
                    "inventory_gained": check_gained_items,
                    "pre_access": pre_acc,
                    "available_ages": avail_ages,
                    "logic_mode": logic_mode,
                    "logic_location": logic_loc,
                    "expected_price": exp_price,
                    "observed_paid": observed_paid,
                    "rupees_before": prev_rupees,
                    "rupees_after": new_rupees,
                    "wallet_cap": pre_wallet_cap,
                },
            )

            # --- Passive Logic Anomaly Checks (only when active seed matches running save) ---
            if seed_active:
                self._evaluate_collection_anomalies(
                    cid=cid,
                    cname=cname,
                    reg=reg,
                    cat=cat,
                    planned_item=planned_item,
                    modded_actor=modded_actor,
                    vanilla_expected=vanilla_expected,
                    inventory_gained=check_gained_items,
                    pre_acc=pre_acc,
                    avail_ages=avail_ages,
                    logic_mode=logic_mode,
                    logic_loc=logic_loc,
                    missing_souls=missing_souls,
                    pre_inv=pre_inventory,
                    prev_rupees=prev_rupees,
                    new_rupees=new_rupees,
                    pre_wallet_cap=pre_wallet_cap,
                    exp_price=exp_price,
                    observed_paid=observed_paid,
                    suppress_blocked_minigame=mg_suppress_blocked,
                )

        # 3) Raw bool64 flips: distinguish randomized pot/crate shatter (drop spawned) vs vanilla skipped actors
        for h64, val64 in bool64_map.items():
            if val64 is True and prev_bool64.get(h64) is not True:
                if int(h64) in self.index.bool64_to_checks:
                    continue
                rand_cid = self.index.hash_u64_to_check.get(int(h64), "")
                rand_chk = self.index.checks_by_id.get(rand_cid) if rand_cid else None
                if rand_cid and rand_chk and rand_chk.get("randomized") is not False:
                    if rand_cid in seen_cids:
                        continue
                    rcat = check_category_from_id(rand_cid, rand_chk)
                    ev_k = "POT" if rcat == "pots" else ("CRATE" if rcat == "crates" else "ENV")
                    tmeta = self.index.tracking_checks.get(rand_cid) or {}
                    ritem = str(tmeta.get("item") or tmeta.get("reward") or "item")
                    rname = str(rand_chk.get("name") or rand_cid)
                    self._record_event(
                        kind=ev_k,
                        severity="INFO",
                        check_id=rand_cid,
                        summary=f"[{rcat.upper()} SHATTERED] {rname} broken — spawned randomized drop ({ritem}), waiting for pickup",
                        details={"check_id": rand_cid, "hash_u64": str(h64), "planned_item": ritem},
                    )
                    continue
                actors = self.index.actors_by_hash.get(int(h64))
                if actors:
                    ae = actors[0]
                    if ae.category in _ENV_CATEGORIES:
                        self.crates_env_broken_count += 1
                    ev_k = "POT" if ae.category == "pots" else ("CRATE" if ae.category == "crates" else "ENV")
                    self._record_event(
                        kind=ev_k,
                        severity="INFO",
                        summary=(
                            f"[VANILLA {ae.category.upper()}] {ae.vanilla_gyaml} in {ae.banc_stem} "
                            f"(room={ae.room}, pos=({ae.x}, {ae.y}, {ae.z})) — not a check: {ae.skip_reason or 'vanilla'}"
                        ),
                        details=asdict(ae),
                    )
                else:
                    self._record_raw_change("bool64", int(h64), prev_bool64.get(h64), True)

        # 4) Delayed shop check payment correlation OR vanilla shop / NPC purchase detection
        if rupee_delta < 0 and not shop_spend_claimed:
            spent = -rupee_delta
            pend = self._pending_shop_purchase
            if pend is not None and (now_mono - float(pend["ts"])) <= 8.0 and pend.get("banc") == new_banc:
                self._pending_shop_purchase = None
                pcid = str(pend["cid"])
                pitem = str(pend["planned_item"] or "")
                exp_p = pend.get("exp_price")
                rebate = _RUPEE_ITEM_VALUES.get(pitem, 0)
                gross_paid = spent + rebate if (rebate and prev_rupees <= int(pend["rupees_at_buy"]) and spent != exp_p) else spent
                sh_entry = self.index.shops_by_id.get(pcid)
                if sh_entry is not None:
                    sh_entry.observed_paid = gross_paid
                for existing_anom in reversed(self.anomalies):
                    if existing_anom.check_id == pcid and (existing_anom.observed_paid in (None, 0)):
                        existing_anom.observed_paid = gross_paid
                        existing_anom.rupees_after = new_rupees
                        break
                rebate_note = f" (gross {gross_paid}r minus +{rebate}r reward = -{spent}r net)" if gross_paid != spent else ""
                self._record_event(
                    kind="SHOP",
                    severity="INFO",
                    check_id=pcid,
                    summary=(
                        f"[SHOP PAYMENT] {pend['cname']} -> purchased '{pitem or 'item'}' | "
                        f"paid={gross_paid}r{rebate_note} (expected={exp_p if exp_p is not None else '?'}r) "
                        f"| vanilla={pend.get('vanilla_expected') or '—'}"
                    ),
                    details={
                        "check_id": pcid,
                        "name": pend["cname"],
                        "planned_item": pitem,
                        "vanilla_expected": pend.get("vanilla_expected") or "",
                        "observed_paid": gross_paid,
                        "net_rupee_delta": -spent,
                        "expected_price": exp_p,
                        "rupees_before": prev_rupees,
                        "rupees_after": new_rupees,
                    },
                )
                if seed_active and exp_p is not None:
                    self._evaluate_shop_price_anomalies(
                        cid=pcid,
                        cname=str(pend["cname"]),
                        reg=str(pend["region"]),
                        cat=str(pend["cat"]),
                        planned_item=pitem,
                        modded_actor=str(pend.get("modded_actor") or ""),
                        vanilla_expected=str(pend.get("vanilla_expected") or ""),
                        inventory_gained=list(pend.get("inventory_gained") or ()),
                        pre_acc=str(pend.get("pre_acc") or "available"),
                        avail_ages=list(pend.get("avail_ages") or ()),
                        logic_mode=str(pend.get("logic_mode") or ""),
                        logic_loc=str(pend.get("logic_loc") or ""),
                        missing_souls=list(pend.get("missing_souls") or ()),
                        pre_inv=dict(pend.get("pre_inv") or {}),
                        prev_rupees=int(pend.get("rupees_at_buy") or prev_rupees),
                        new_rupees=new_rupees,
                        pre_wallet_cap=int(pend.get("pre_wallet_cap") or pre_wallet_cap),
                        exp_price=int(exp_p),
                        observed_paid=gross_paid,
                    )
            else:
                near_shop = [a for a in self.nearby_actors(max_dist=18.0) if a["category"] in ("shop", "scrub")]
                recent_gain = (
                    self._recent_inventory_gain[2]
                    if (
                        self._recent_inventory_gain is not None
                        and (now_mono - self._recent_inventory_gain[0]) <= 8.0
                        and self._recent_inventory_gain[1] == new_banc
                    )
                    else []
                )
                if near_shop or "shop" in new_banc.lower():
                    nearest_lbl = near_shop[0]["name"] if near_shop else new_banc
                    bought_lbl = f" for {', '.join(recent_gain)}" if recent_gain else " (repeatable/vanilla refill or scrub)"
                    if recent_gain:
                        self._recent_inventory_gain = None
                    self._record_event(
                        kind="SHOP",
                        severity="INFO",
                        summary=f"[SHOP/REFILL SPEND] Spent {spent} rupees ({prev_rupees} -> {new_rupees}) near {nearest_lbl}{bought_lbl}",
                        details={
                            "spent": spent,
                            "purchased_items": recent_gain,
                            "rupees_before": prev_rupees,
                            "rupees_after": new_rupees,
                            "near": near_shop[:3],
                        },
                    )
                else:
                    self._record_event(
                        kind="ITEM",
                        severity="INFO",
                        summary=f"Rupees -{spent} ({prev_rupees} -> {new_rupees}) in {new_area or new_banc or 'world'}",
                        details={"spent": spent, "rupees_before": prev_rupees, "rupees_after": new_rupees},
                    )

        # 5) Inventory, Forging & Rupee Deltas
        for recipe in forging.RECIPES:
            craft_h = murmur3(f"RandoCraft.{recipe.id}")
            if bools_map.get(craft_h) is True and prev_bools.get(craft_h) is not True:
                self._record_event(
                    kind="ITEM",
                    severity="OK",
                    summary=f"[FORGED] {recipe.label} at {recipe.smithy.title()} ({recipe.ap_item})",
                    details={
                        "recipe_id": recipe.id,
                        "smithy": recipe.smithy,
                        "crafted_item": recipe.ap_item,
                        "forging_progress": dict(self.forging_progress),
                    },
                )
        if tick_inv_deltas:
            parts = []
            for k, (b, a) in tick_inv_deltas.items():
                note = " [unstrung — requires Fairy Bow]" if (a > b and k in self.parked_arrows) else ""
                parts.append(f"{k}: {b}->{a}{note}")
            self._record_event(
                kind="ITEM",
                severity="OK",
                summary="Inventory updated: " + ", ".join(parts),
                details={
                    "deltas": {k: {"before": b, "after": a} for k, (b, a) in tick_inv_deltas.items()},
                    "parked_arrows": list(self.parked_arrows),
                },
            )
        elif rupee_delta > 0:
            near_vanilla_pots = [
                a for a in self.nearby_actors(max_dist=5.5) if a["category"] in ("pots", "crates") and not a["randomized"]
            ]
            hint = ""
            if near_vanilla_pots:
                vp = near_vanilla_pots[0]
                hint = f" (near vanilla {vp['category'][:-1] if vp['category'].endswith('s') else vp['category']} {vp['gyaml']} @ {vp['dist_m']}m: {vp['skip_reason']})"
            self._record_event(
                kind="ITEM",
                severity="INFO",
                summary=f"Rupees +{rupee_delta} ({prev_rupees} -> {new_rupees}){hint}",
                details={"rupee_delta": rupee_delta, "near_vanilla": near_vanilla_pots[:2]},
            )

        # 6) Track raw bool / enum changes for the Raw Flag Watch tab
        for h, val in bools_map.items():
            if prev_bools.get(h) != val and int(h) not in self.index.bool_to_checks:
                self._record_raw_change("bool", int(h), prev_bools.get(h), val)
        prev_enums = prev.get("enum") or {}
        for h, val in (snap.get("enum") or {}).items():
            if prev_enums.get(h) != val:
                self._record_raw_change("enum", int(h), prev_enums.get(h), val)

        self._prev_snap = self._slim_copy(snap)
        return self.events[start_idx:]

    def _record_raw_change(self, table: str, h: int, before: Any, after: Any) -> None:
        fname = self.index.flag_names.get(h, "")
        if any(tok in fname for tok in _NOISY_SCALAR_STRINGS):
            return
        row = {
            "hms": _local_hms(),
            "area": self.current_area or self.current_banc,
            "table": table,
            "hash": str(h),
            "hex": hex(h),
            "name": fname or "<unknown>",
            "before": before,
            "after": after,
        }
        self.raw_flag_changes.append(row)
        if len(self.raw_flag_changes) > 1500:
            del self.raw_flag_changes[:300]

    @staticmethod
    def _describe_item_context(
        *,
        cat: str,
        planned_item: str,
        modded_actor: str,
        vanilla_expected: str,
        inventory_gained: list[str],
    ) -> str:
        verb = "Purchased" if cat in ("shop", "scrub") else "Obtained"
        item_lbl = planned_item or (", ".join(inventory_gained) if inventory_gained else "unknown reward")
        parts = [f"{verb} item='{item_lbl}'"]
        if inventory_gained and planned_item:
            parts.append(f"inv_delta=[{', '.join(inventory_gained)}]")
        if modded_actor:
            parts.append(f"actor={modded_actor}")
        if vanilla_expected:
            parts.append(f"vanilla_expected='{vanilla_expected}'")
        return " | ".join(parts)

    def _record_anomaly(
        self,
        *,
        sev: str,
        code: str,
        cid: str,
        cname: str,
        reg: str,
        cat: str,
        planned_item: str,
        modded_actor: str,
        vanilla_expected: str,
        inventory_gained: list[str],
        pre_acc: str,
        avail_ages: list[str],
        logic_mode: str,
        logic_loc: str,
        missing_souls: list[str],
        pre_inv: dict[str, int],
        prev_rupees: int | None,
        new_rupees: int | None,
        pre_wallet_cap: int,
        exp_price: int | None,
        observed_paid: int | None,
        explanation: str,
    ) -> None:
        anom = LogicAnomaly(
            timestamp=_utc_iso(),
            hms=_local_hms(),
            severity=sev,
            code=code,
            check_id=cid,
            check_name=cname,
            region=reg,
            category=cat,
            planned_item=planned_item,
            pre_access=pre_acc,
            available_ages=avail_ages,
            logic_mode=logic_mode,
            logic_location=logic_loc,
            player_age=self.current_age,
            area=self.current_area,
            banc=self.current_banc,
            pos=self.current_pos,
            rupees_before=prev_rupees,
            rupees_after=new_rupees,
            wallet_cap=pre_wallet_cap,
            missing_souls=missing_souls,
            inventory_snapshot=dict(pre_inv),
            explanation=explanation,
            vanilla_expected=vanilla_expected,
            modded_actor=modded_actor,
            inventory_gained=list(inventory_gained),
            expected_price=exp_price,
            observed_paid=observed_paid,
        )
        self.anomalies.append(anom)
        self._record_event(
            kind="ANOMALY",
            severity="CRITICAL" if sev == "CRITICAL" else "WARN",
            check_id=cid,
            summary=f"[{code}] {cname} ({reg}): {explanation}",
            details=anom.to_dict(),
        )

    def _evaluate_shop_price_anomalies(
        self,
        *,
        cid: str,
        cname: str,
        reg: str,
        cat: str,
        planned_item: str,
        modded_actor: str,
        vanilla_expected: str,
        inventory_gained: list[str],
        pre_acc: str,
        avail_ages: list[str],
        logic_mode: str,
        logic_loc: str,
        missing_souls: list[str],
        pre_inv: dict[str, int],
        prev_rupees: int,
        new_rupees: int,
        pre_wallet_cap: int,
        exp_price: int,
        observed_paid: int,
    ) -> None:
        item_ctx = self._describe_item_context(
            cat=cat,
            planned_item=planned_item,
            modded_actor=modded_actor,
            vanilla_expected=vanilla_expected,
            inventory_gained=inventory_gained,
        )
        if observed_paid > 0 and observed_paid != exp_price:
            self._record_anomaly(
                sev="MEDIUM",
                code="SHOP_PRICE_MISMATCH",
                cid=cid,
                cname=cname,
                reg=reg,
                cat=cat,
                planned_item=planned_item,
                modded_actor=modded_actor,
                vanilla_expected=vanilla_expected,
                inventory_gained=inventory_gained,
                pre_acc=pre_acc,
                avail_ages=avail_ages,
                logic_mode=logic_mode,
                logic_loc=logic_loc,
                missing_souls=missing_souls,
                pre_inv=pre_inv,
                prev_rupees=prev_rupees,
                new_rupees=new_rupees,
                pre_wallet_cap=pre_wallet_cap,
                exp_price=exp_price,
                observed_paid=observed_paid,
                explanation=(
                    f"Paid {observed_paid} rupees for '{cname}', but seed metadata expected {exp_price} rupees "
                    f"({item_ctx})."
                ),
            )
        if max(exp_price, observed_paid) > CHILD_WALLET and int(pre_inv.get("Progressive Wallet", 0)) == 0:
            self._record_anomaly(
                sev="HIGH",
                code="WALLET_CAPACITY_BYPASS",
                cid=cid,
                cname=cname,
                reg=reg,
                cat=cat,
                planned_item=planned_item,
                modded_actor=modded_actor,
                vanilla_expected=vanilla_expected,
                inventory_gained=inventory_gained,
                pre_acc=pre_acc,
                avail_ages=avail_ages,
                logic_mode=logic_mode,
                logic_loc=logic_loc,
                missing_souls=missing_souls,
                pre_inv=pre_inv,
                prev_rupees=prev_rupees,
                new_rupees=new_rupees,
                pre_wallet_cap=pre_wallet_cap,
                exp_price=exp_price,
                observed_paid=observed_paid,
                explanation=(
                    f"Purchased '{cname}' (price {max(exp_price, observed_paid)}r) with Progressive Wallet=0 "
                    f"({item_ctx})."
                ),
            )

    def _minigame_auto_win_status(
        self,
        cid: str,
        pre_acc: str,
        pre_states: dict[str, dict[str, Any]],
        now_mono: float,
    ) -> tuple[str, bool]:
        """Account for multi-prize minigame auto-win chaining (patching/minigame_rewards.py).

        Returns ``(note, suppress_blocked_anomaly)``. Wrong-age collections are never suppressed.
        """
        group = minigame_group_for_check(cid)
        if group is None:
            return "", False
        allowed_ages = group["allowed_ages"]
        if self.current_age in ("child", "adult") and self.current_age not in allowed_ages:
            return "", False

        gkey = str(group["key"])
        recent = self._recent_minigame_wins.get(gkey)
        recent_same_win = bool(
            recent is not None
            and (now_mono - float(recent[0])) <= 30.0
            and (not recent[1] or not self.current_banc or recent[1] == self.current_banc)
        )
        sibling_available = any(
            (pre_states.get(sib) or {}).get("access") == "available"
            for sib in group["check_ids"]
            if sib != cid
        )
        open_qol = bool(group.get("open_without_vanilla_gate"))
        note = f"{group['label']} ({group['feature']})"

        if pre_acc == "available":
            self._recent_minigame_wins[gkey] = (now_mono, self.current_banc, cid)
            if recent_same_win and recent is not None and recent[2] != cid:
                return note, False
            return "", False

        if pre_acc == "blocked" and (open_qol or sibling_available or recent_same_win):
            self._recent_minigame_wins[gkey] = (now_mono, self.current_banc, cid)
            return note, True

        return "", False

    def _evaluate_collection_anomalies(
        self,
        *,
        cid: str,
        cname: str,
        reg: str,
        cat: str,
        planned_item: str,
        modded_actor: str = "",
        vanilla_expected: str = "",
        inventory_gained: list[str] | None = None,
        pre_acc: str,
        avail_ages: list[str],
        logic_mode: str,
        logic_loc: str,
        missing_souls: list[str],
        pre_inv: dict[str, int],
        prev_rupees: int,
        new_rupees: int,
        pre_wallet_cap: int,
        exp_price: int | None,
        observed_paid: int | None,
        suppress_blocked_minigame: bool = False,
    ) -> None:
        gained_list = list(inventory_gained or ())
        item_ctx = self._describe_item_context(
            cat=cat,
            planned_item=planned_item,
            modded_actor=modded_actor,
            vanilla_expected=vanilla_expected,
            inventory_gained=gained_list,
        )

        def _emit_anomaly(sev: str, code: str, explanation: str) -> None:
            self._record_anomaly(
                sev=sev,
                code=code,
                cid=cid,
                cname=cname,
                reg=reg,
                cat=cat,
                planned_item=planned_item,
                modded_actor=modded_actor,
                vanilla_expected=vanilla_expected,
                inventory_gained=gained_list,
                pre_acc=pre_acc,
                avail_ages=avail_ages,
                logic_mode=logic_mode,
                logic_loc=logic_loc,
                missing_souls=missing_souls,
                pre_inv=pre_inv,
                prev_rupees=prev_rupees,
                new_rupees=new_rupees,
                pre_wallet_cap=pre_wallet_cap,
                exp_price=exp_price,
                observed_paid=observed_paid,
                explanation=explanation,
            )

        if pre_acc == "blocked" and not suppress_blocked_minigame:
            soul_note = f" Missing souls reported: {', '.join(missing_souls)}." if missing_souls else ""
            _emit_anomaly(
                "CRITICAL",
                "OUT_OF_LOGIC_COLLECTION",
                (
                    f"Collected '{cname}' as {self.current_age or '?'} while solver marked it BLOCKED — "
                    f"{item_ctx} (logic_location={logic_loc or 'None'}, mode={logic_mode}).{soul_note}"
                ),
            )
        elif pre_acc == "unknown":
            _emit_anomaly(
                "MEDIUM",
                "UNKNOWN_LOGIC_COLLECTED",
                (
                    f"Collected randomized check '{cname}' whose logic state was UNKNOWN — "
                    f"{item_ctx} (logic={logic_mode!r}, location={logic_loc or 'unmapped'})."
                ),
            )
        elif self.current_age in ("child", "adult") and avail_ages and self.current_age not in avail_ages:
            _emit_anomaly(
                "HIGH",
                "WRONG_AGE_COLLECTION",
                (
                    f"Collected '{cname}' as {self.current_age}, but logic only predicted reachability as {avail_ages} — "
                    f"{item_ctx} (logic_location={logic_loc})."
                ),
            )

        if cat in ("shop", "scrub") and exp_price is not None and observed_paid is not None and observed_paid > 0:
            self._evaluate_shop_price_anomalies(
                cid=cid,
                cname=cname,
                reg=reg,
                cat=cat,
                planned_item=planned_item,
                modded_actor=modded_actor,
                vanilla_expected=vanilla_expected,
                inventory_gained=gained_list,
                pre_acc=pre_acc,
                avail_ages=avail_ages,
                logic_mode=logic_mode,
                logic_loc=logic_loc,
                missing_souls=missing_souls,
                pre_inv=pre_inv,
                prev_rupees=prev_rupees,
                new_rupees=new_rupees,
                pre_wallet_cap=pre_wallet_cap,
                exp_price=exp_price,
                observed_paid=observed_paid,
            )

    @staticmethod
    def _slim_copy(snap: dict[str, Any]) -> dict[str, Any]:
        return {
            "bool": dict(snap.get("bool") or {}),
            "bool64": dict(snap.get("bool64") or {}),
            "int": dict(snap.get("int") or {}),
            "float": dict(snap.get("float") or {}),
            "enum": dict(snap.get("enum") or {}),
            "strings": dict(snap.get("strings") or {}),
            "vectors": dict(snap.get("vectors") or {}),
        }

    def nearby_actors(self, max_dist: float = 35.0) -> list[dict[str, Any]]:
        """Return indexed pots, crates, rocks, chests, freestanding, shop & scrub actors near Link in the current Banc."""
        if not self.current_banc:
            return []
        candidates = list(self.index.actors_by_banc.get(self.current_banc) or [])
        if not candidates:
            base = re.sub(r"_(?:Child|Adult)$", "", self.current_banc)
            candidates = list(self.index.actors_by_banc.get(base) or [])
        if not candidates:
            return []

        px, py, pz = self.current_pos if self.current_pos is not None else (0.0, 0.0, 0.0)
        has_pos = self.current_pos is not None
        bool64 = (self._prev_snap or {}).get("bool64") or {}
        out: list[dict[str, Any]] = []
        for ae in candidates:
            dist = math.sqrt((ae.x - px) ** 2 + (ae.y - py) ** 2 + (ae.z - pz) ** 2) if has_pos else 0.0
            if has_pos and dist > max_dist:
                continue
            st = self.last_check_states.get(ae.check_id) if ae.check_id else None
            completed = bool(st.get("completed")) if st else bool(bool64.get(ae.hash_u64))
            access = str(st.get("access") or "—") if st else ("vanilla" if not ae.randomized else "—")
            price = None
            if ae.check_id in self.index.shops_by_id:
                price = self.index.shops_by_id[ae.check_id].expected_price
            out.append(
                {
                    "dist_m": round(dist, 1) if has_pos else None,
                    "category": ae.category,
                    "name": ae.check_name or ae.vanilla_gyaml,
                    "gyaml": ae.vanilla_gyaml,
                    "room": ae.room,
                    "pos": (ae.x, ae.y, ae.z),
                    "hash_u64": str(ae.hash_u64),
                    "randomized": ae.randomized,
                    "check_id": ae.check_id,
                    "planned_item": ae.planned_item,
                    "price": price,
                    "completed": completed,
                    "access": access,
                    "skip_reason": ae.skip_reason,
                }
            )
        out.sort(key=lambda r: (r["dist_m"] if r["dist_m"] is not None else 9999.0, r["category"], r["name"]))
        return out

    def build_discord_summary(self) -> str:
        """Compact Discord-ready codeblock (<1900 chars) summarizing caught logic anomalies & session stats."""
        mf = self.index.manifest
        sdoc = mf.get("settings") if isinstance(mf.get("settings"), dict) else {}
        fopts = sdoc.get("full") if isinstance(sdoc.get("full"), dict) else {}
        rev_str = f" (rev {mf['patch_revision']})" if "patch_revision" in mf else ""
        lines = [
            "```yaml",
            "OoTR Live Logic Debugger — Session Summary",
            f"Seed ID: {self.index.seed_id[:16] or 'N/A'} | Gen: {mf.get('generator_version', 'N/A')}{rev_str}",
            (
                f"Modes: bridge={fopts.get('bridge', 'vanilla')} | gbk={fopts.get('shuffle_ganon_bosskey', 'vanilla')} "
                f"| trade={fopts.get('adult_trade', 'vanilla')} | economy={sdoc.get('economy_preset', 'vanilla')} "
                f"| auto_skip={bool(sdoc.get('auto_skip_cutscenes') or fopts.get('auto_skip_cutscenes'))} "
                f"| toasts={sdoc.get('in_game_toasts', True) is not False}"
            ),
            f"Area: {self.current_area or self.current_banc or 'N/A'} ({self.current_age or '?'}) | Checks: {self.checks_collected_count} | Pots: {self.pots_broken_count} | Crates/Env: {self.crates_env_broken_count} | Shops: {self.shop_purchases_count}",
            f"Runtime Logic Anomalies: {len(self.anomalies)} | Static Seed Warnings: {len(self.index.static_issues)}",
        ]
        if self.forging_progress.get("enabled"):
            fp = self.forging_progress
            lines.append(
                f"Forging: {len(fp.get('crafted_recipes', ()))}/{fp.get('total_recipes', 0)} crafted | "
                f"{len(fp.get('held_components', {}))} components held | "
                f"Membership Card: {'Yes' if fp.get('membership_card') else 'No'}"
            )
        if self.anomalies:
            lines.append("--- Caught Runtime Anomalies ---")
            for a in self.anomalies[-8:]:
                p_str = f"({a.pos[0]:.0f},{a.pos[1]:.0f},{a.pos[2]:.0f})" if a.pos else ""
                item_str = f" got={a.planned_item!r}" if a.planned_item else ""
                van_short = a.vanilla_expected.split(" — ", 1)[0] if a.vanilla_expected else ""
                van_str = f" vanilla={van_short!r}" if van_short else ""
                paid_str = f" paid={a.observed_paid}r" if (a.observed_paid and a.observed_paid > 0) else ""
                lines.append(
                    f"[{a.severity}] {a.code}: {a.check_name} ({a.region}) age={a.player_age} pre={a.pre_access}"
                    f"{item_str}{van_str}{paid_str} {p_str}"
                )
        elif self.index.static_issues:
            lines.append("--- Top Static Seed Audit Notes ---")
            for s in self.index.static_issues[:6]:
                lines.append(f"[{s.severity}] {s.code}: {s.check_name} ({s.region})")
        lines.append("```")
        text = "\n".join(lines)
        return text[:1950]

    def export_markdown_report(self, out_path: Path | None = None) -> Path:
        """Write a comprehensive Markdown report for sharing with the OoTR dev team."""
        if out_path is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = self.log_dir / f"logic_debug_report_{stamp}.md"
        mf = self.index.manifest
        sdoc = mf.get("settings") if isinstance(mf.get("settings"), dict) else {}
        fopts = sdoc.get("full") if isinstance(sdoc.get("full"), dict) else {}
        lines = [
            "# OoTR Live Logic Debugger Report",
            "",
            f"- **Generated:** `{_utc_iso()}`",
            f"- **Seed Folder:** `{self.index.seed_dir or 'None'}`",
            f"- **Seed ID:** `{self.index.seed_id or 'N/A'}`",
            f"- **Generator / Patch Rev / App Version:** `{mf.get('generator_version', 'N/A')}` / `{mf.get('patch_revision', 'N/A')}` / `{mf.get('app_version', 'N/A')}`",
            (
                f"- **Seed Modes:** bridge=`{fopts.get('bridge', 'vanilla')}`, gbk=`{fopts.get('shuffle_ganon_bosskey', 'vanilla')}`, "
                f"adult_trade=`{fopts.get('adult_trade', 'vanilla')}`, boss_rewards=`{fopts.get('shuffle_boss_rewards', 'vanilla')}`, "
                f"economy=`{sdoc.get('economy_preset', 'vanilla')}`, auto_skip=`{bool(sdoc.get('auto_skip_cutscenes') or fopts.get('auto_skip_cutscenes'))}`, "
                f"toasts=`{sdoc.get('in_game_toasts', True) is not False}`"
            ),
            f"- **Session JSONL Trace:** `{self.session_jsonl_path}`",
            f"- **Current State:** Area `{self.current_area}` (`{self.current_banc}`), Age `{self.current_age}`, Rupees `{self.current_rupees}/{self.wallet_cap}`",
            f"- **Totals Observed:** `{self.checks_collected_count}` checks, `{self.pots_broken_count}` pots, `{self.crates_env_broken_count}` crates/env, `{self.shop_purchases_count}` shop/scrub purchases",
            *(
                [
                    f"- **Forging Progress:** `{len(self.forging_progress.get('crafted_recipes', ()))}/{self.forging_progress.get('total_recipes', 0)}` crafted, "
                    f"`{len(self.forging_progress.get('held_components', {}))}` components held, "
                    f"Membership Card `{'Yes' if self.forging_progress.get('membership_card') else 'No'}`"
                ]
                if self.forging_progress.get("enabled")
                else []
            ),
            "",
            f"## 1. Runtime Logic Anomalies ({len(self.anomalies)})",
            "",
        ]
        if not self.anomalies:
            lines.append("_No runtime out-of-logic or age/price anomalies triggered during this session._\n")
        else:
            for idx, a in enumerate(self.anomalies, 1):
                van_line = f" | **Vanilla Expected:** `{a.vanilla_expected}`" if a.vanilla_expected else ""
                act_line = f" | **Modded Actor:** `{a.modded_actor}`" if a.modded_actor else ""
                paid_line = (
                    f" | **Price:** paid `{a.observed_paid}r` vs expected `{a.expected_price}r`"
                    if (a.expected_price is not None or a.observed_paid is not None)
                    else ""
                )
                lines.extend(
                    [
                        f"### {idx}. `[{a.severity}]` `{a.code}` — {a.check_name} ({a.region})",
                        f"- **Check ID:** `{a.check_id}` | **Category:** `{a.category}` | **Purchased / Obtained Item:** `{a.planned_item or '—'}`{act_line}{van_line}{paid_line}",
                        f"- **Pre-Collection Logic:** `access={a.pre_access}`, `available_ages={a.available_ages}`, `mode={a.logic_mode}`, `location={a.logic_location}`",
                        f"- **Player Context:** age=`{a.player_age}`, banc=`{a.banc}`, pos=`{a.pos}`, rupees=`{a.rupees_before} -> {a.rupees_after}` (wallet `{a.wallet_cap}`)",
                        f"- **Explanation:** {a.explanation}",
                        f"- **Inventory at Collection:** `{json.dumps(a.inventory_snapshot, sort_keys=True)}`",
                        "",
                    ]
                )

        lines.extend([f"## 2. Shop & Scrub Purchases ({self.shop_purchases_count} completed / {len(self.index.shops_by_id)} indexed)", ""])
        purchased_shops = [s for s in self.index.shops_by_id.values() if s.purchased_at or self.last_check_states.get(s.check_id, {}).get("completed")]
        if not purchased_shops:
            lines.append("_No shop or scrub checks purchased yet._\n")
        else:
            lines.append("| Check | Region | Kind | Purchased Item | Vanilla Expected | Expected Price | Observed Paid | Gate |")
            lines.append("|---|---|---|---|---|---:|---:|---|")
            for s in purchased_shops:
                ep = f"{s.expected_price}r" if s.expected_price is not None else "?"
                op = f"{s.observed_paid}r" if s.observed_paid is not None else "(prior)"
                vw = format_vanilla_ware(s.vanilla_ware, s.slot) or "—"
                lines.append(f"| `{s.name}` | {s.region} | {s.kind} | {s.planned_item} | {vw} | {ep} | {op} | {s.sold_out_gate or '—'} |")
            lines.append("")

        lines.extend([f"## 3. Static Seed Logic Audit ({len(self.index.static_issues)})", ""])
        if not self.index.static_issues:
            lines.append("_No static seed logic warnings._\n")
        else:
            lines.append("| Severity | Code | Check | Region | Detail |")
            lines.append("|---|---|---|---|---|")
            for iss in self.index.static_issues[:80]:
                lines.append(f"| **{iss.severity}** | `{iss.code}` | `{iss.check_name}` | {iss.region} | {iss.detail} |")
            lines.append("")

        lines.extend(["## 4. Recent Session Timeline (last 60 events)", ""])
        for ev in self.events[-60:]:
            lines.append(f"- `{ev.hms}` **[{ev.kind}/{ev.severity}]** `{ev.area or ev.banc}`: {ev.summary}")
        lines.append("")

        out_path.write_text("\n".join(lines), encoding="utf-8")
        return out_path
