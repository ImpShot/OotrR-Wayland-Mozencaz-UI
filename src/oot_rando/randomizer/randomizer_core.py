"""Versioned local generator: prudent adapters plus the complete AP-glitchless mode.

RNG protocol sha256-counter-v1 hashes canonical settings + a big-endian counter,
then uses rejection sampling. It does not depend on Python's random implementation.
When ``Settings.full`` is set, every chest is placed by the glitchless solver of
``full_randomizer`` (AP OoT rules read from the local Archipelago installation)
and verified by an independent sweep before any file is written.
"""
from dataclasses import dataclass, field, fields
import hashlib
import json
from pathlib import Path
import tempfile

import zstandard as zstd

from oot_rando.formats.inspect_nup import Nup
from oot_rando.formats.inspect_resources import Byml, decompress, dictionaries, sarc
from oot_rando.patching.randomize_kokiri import BUILD, TITLE, MAP, RESTBL, CHESTS, POOL, check_supported_game, patch_map
from oot_rando.patching.qol_patches import (STATIC, STATIC_SOURCE_SHA256, DYNAMIC_SOURCE_SHA256, PHYSICS, EVENT_SETTINGS,
                         patch_forest, patch_baked_wall, sha256, cutscene_files, patch_dialogues,
                         KOKIRI_SHOP_PACKS, KOKIRI_SHORT_STOCK_HIDDEN, open_kokiri_shop_maps, scan_seed_npcs,
                         release_kokiri_shop_goods, BOMB_LIFT_PACKS, free_bomb_lift,
                         DC_BOULDER_MODULE, let_bombs_break_dc_boulder, SCRUB_FLOW, keep_one_scrub_good,
                         ACTION_GUIDE_FLOW, ocarina_guide_on_get,
                         SWORD_CHEST_FLOW, skip_kokiri_sword_cutscene,
                         NOCTURNAL_SKULLTULA_MAPS, nocturnal_skulltula_edits,
                         NIGHT_SKULLTULA_MODULE, keep_night_skulltulas_by_day)
from oot_rando.game.randomizer_categories import CATEGORIES
from oot_rando.game.world_maps import SAFE_CATEGORIES, build_world, effective_members
from oot_rando.game.resource_allocations import allocation, grow_resources, add_resources, pack_member_growths
from oot_rando.formats.byml_writer import lift_actors, patch_strings
from oot_rando.logic import rando_options
from oot_rando.archipelago.bridge import check_patch
from oot_rando.formats import byml_codec
from oot_rando.game.extra_sources import event_paths
from oot_rando.game.extra_sources import scan_world
from oot_rando.game.item_forms import add_rsdb_rows
from oot_rando.game.item_forms import build_pack
from oot_rando.game.item_forms import canonical_of
from oot_rando.game.item_forms import derived_actors
from oot_rando.game.item_forms import ground_lift
from oot_rando.game.item_forms import is_derived
from oot_rando.game.item_forms import world_scale
from oot_rando.game.tracking_metadata import GAMEDATA
from oot_rando.game.tracking_metadata import add_saved_flags
from oot_rando.logic.world import World
from oot_rando.patching import adult_start
from oot_rando.patching import fire_arrows
from oot_rando.patching import song_models
from oot_rando.patching import special_item_shuffle
from oot_rando.patching.ap_mailbox import key_items as _mailbox_key_items
from oot_rando.patching.ap_mailbox import records
from oot_rando.patching.event_info import flow_name
from oot_rando.patching.event_info import flow_path
from oot_rando.patching.event_patch import add_collection_markers
from oot_rando.patching.event_patch import patch_event_params
from oot_rando.patching.key_adapter import is_key_actor as _is_key_actor
from oot_rando.patching.master_sword_item import MASTER_SWORD_ACTOR
from oot_rando.patching.progressive import add_converter_calls
from oot_rando.patching.progressive import hook_sites
from oot_rando.patching.progressive import is_token
from oot_rando.patching.qol_patches import GIFT_AFTER_CUTSCENE
from oot_rando.patching.qol_patches import SARIA_GIFT_FLOW
from oot_rando.patching.qol_patches import bypass_cutscene_gift
from oot_rando.patching.qol_patches import give_gift_after
from oot_rando.patching.qol_patches import saria_add_before_display
from oot_rando.patching.repeatable_adapter import limit_shop_stock
from oot_rando.patching.repeatable_adapter import shop_stock_edits
from oot_rando.patching.song_adapter import patch_flow as patch_song_flow
from oot_rando.patching.song_adapter import plan_song_flows
from oot_rando.patching.song_adapter import site_kind
from oot_rando.patching.soul_adapter import RSDB_FILES
from oot_rando.patching.soul_adapter import build_soul_files
from oot_rando.patching.soul_adapter import presence_changes

GENERATOR_VERSION = '0.12.40'  # Integrate stable NPC, cutscene and AP rules into dev.
ADAPTER_VERSION = 'ap-glitchless-v5'   # v5: progressive tokens (every copy gives the next level)
# Increment when romfs/actor/item patches change within the same __version__.
PATCH_REVISION = 32
ADULT_MAP = MAP.replace('_Child_', '_Adult_')
# The amiibo menu: given by Kaepora's first field arrival, now never played
# (patching/owl_advice.py, FIELD_ARRIVAL_POUCH). Level-1 Bullet Bag and Quiver
# are no longer seeded unconditionally here; ActionGuide/RandoProgressive,
# forging_adapter, and starting_pouch_items grant them when Slingshot / Bow is
# actually acquired.
STARTING_ITEMS = ('Pouch_Amiibo',)


def ap_records(settings):
    """Reception records of an Archipelago seed (items of this game found in other worlds)."""
    if settings.archipelago is None or not settings.archipelago.get('remote'):
        return []
    return records(settings.archipelago['remote'])


HEART_CONTAINER_ACTORS = frozenset(('Obj_Heart_Container',))
HEART_PIECE_ACTORS = frozenset((
    'Obj_Heart_Piece',
    'Obj_GerudoValley_Heart_Piece',
    'Obj_Heart_Piece_Digging_Hole',
    'Obj_Heart_Piece_MiniGame',
    'Pouch_Heart_Piece',
))
DEFAULT_QUARTER_HEARTS = 12
MAX_QUARTER_HEARTS = 80


def _starting_entries(full):
    full = full or {}
    return ((full.get('archipelago') or {}).get('starting') if full.get('archipelago') else full.get('starting')) or []


def starting_heart_values(full):
    """Saved PlayerStatus.MaxLife / Life start values for starting Heart Containers & 4-piece sets."""
    containers = 0
    pieces = 0
    for entry in _starting_entries(full):
        actor = entry.get('actor', '') if isinstance(entry, dict) else ''
        item = entry.get('item', '') if isinstance(entry, dict) else str(entry or '')
        if actor in HEART_CONTAINER_ACTORS or item == 'Heart Container':
            containers += 1
        elif actor in HEART_PIECE_ACTORS or item in ('Piece of Heart', 'Piece of Heart (Treasure Chest Game)'):
            pieces += 1
    extra_hearts = containers + (pieces // 4)
    if extra_hearts <= 0:
        return {}
    quarters = min(MAX_QUARTER_HEARTS, DEFAULT_QUARTER_HEARTS + 4 * extra_hearts)
    return {'PlayerStatus.Life': quarters, 'PlayerStatus.MaxLife': quarters}


def starting_pouch_items(full):
    """Actors given silently at the end of the opening: bag, quiver, starting items.

    Starting items come from the Archipelago patch, else from the starting
    inventory option (solo seed, ``full['starting']``).
    """
    full = full or {}
    starting = (full.get('archipelago') or {}).get('starting') if full.get('archipelago') else full.get('starting')
    options = full.get('options')
    # With the Master Sword shuffled, it is a find like any other: not given at start.
    held = (adult_start.START_ACTORS
            if adult_start.enabled(options) and not (options or {}).get('shuffle_master_sword') else ())
    non_heart_actors = []
    piece_actors = []
    direct_pouch_armor = {
        'Obj_Armor_Goron': 'Armor_Adult_Goron',
        'Obj_Armor_Zora': 'Armor_Adult_Zora',
    }
    for s in starting or []:
        actor = s['actor']
        item = s.get('item', '')
        if actor in HEART_CONTAINER_ACTORS or item == 'Heart Container':
            continue
        if actor in HEART_PIECE_ACTORS or item in ('Piece of Heart', 'Piece of Heart (Treasure Chest Game)'):
            piece_actors.append('Obj_Heart_Piece')
            continue
        if item == 'Goron Tunic':
            actor = 'Armor_Adult_Goron'
        elif item == 'Zora Tunic':
            actor = 'Armor_Adult_Zora'
        else:
            actor = direct_pouch_armor.get(actor, actor)
        non_heart_actors.append(actor)
    rem_pieces = piece_actors[:len(piece_actors) % 4]
    items = list(STARTING_ITEMS) + list(held) + non_heart_actors + rem_pieces
    if ({'Item_Range_SlingShot', 'Weapon_Range_SlingShot'} & set(items)
            and not {'Item_BulletBag_Small', 'Item_BulletBag_Medium', 'Item_BulletBag_Large'} & set(items)):
        items.append('Item_BulletBag_Small')
    if ({'Item_Range_Bow', 'Weapon_Range_Bow'} & set(items)
            and not {'Item_Quiver_Small', 'Item_Quiver_Medium', 'Item_Quiver_Large'} & set(items)):
        items.append('Item_Quiver_Small')
    return items
# Archipelago goal flag: after Defeat_Ganon's native "Complete" step (Ganon's death),
# before the transition to Dm_Ending_0000.
GOAL_FLOW, GOAL_EVENT = 'Event/EventFlow/Defeat_Ganon.bfevfl.zs', 'Event37'
GOAL_MARKER_PREFIX = 'RandoGoal.'
SEED_MARKER_PREFIX = 'RandoSeed.'


def save_marker(manifest):
    """Name of the saved flag that binds a save to this seed (set by the new-game opening)."""
    return SEED_MARKER_PREFIX + str(manifest.get('save_seed_id') or manifest.get('seed_id', ''))
CHECKS = [{'id': str(ident), 'region': 'Kokiri Forest',
           'name': f'Four-chest house — slot {i + 1}'}
          for i, ident in enumerate(sorted(CHESTS))]
PRUDENT_POOL = [name for name in POOL if name.startswith('TBox_Rupee_')]
SKIP_OPTIONS = ('skip_locked_cutscenes', 'skip_auto_dialogues', 'skip_chest_cutscenes')
# Omitted from ``to_dict`` while False (earlier seeds keep their identity).
OPTIONAL_SKIPS = SKIP_OPTIONS + ('skulltulas_always_present', 'auto_skip_cutscenes')
# Removed options (≤ 0.7): their patches are part of the broader skips.
LEGACY_SKIPS = {'skip_intro': 'skip_locked_cutscenes'}
# Removed without replacement: NPC dialogue skips crashed in game (turbo A instead).
DROPPED_SKIPS = ('skip_saria_dialogue', 'skip_npc_dialogues')


@dataclass
class Settings:
    seed: str
    randomize_chests: bool = True
    pool: list[str] = field(default_factory=lambda: list(PRUDENT_POOL))
    excluded_checks: list[str] = field(default_factory=list)
    avoid_vanilla: bool = True
    open_forest: bool = True
    economy_preset: str = 'vanilla'
    # Omitted from ``to_dict`` while False. ``skip_locked_cutscenes`` covers the intro
    # and every other locked cutscene (area presentations never play: always on).
    skip_locked_cutscenes: bool = False
    skip_auto_dialogues: bool = False
    # Big chests: lid animation, Link holds the item up, no chest performance.
    skip_chest_cutscenes: bool = False
    # Automatically bypass gameplay timeline movies and forced story/Navi dialogues.
    auto_skip_cutscenes: bool = False
    # Night-only gold skulltulas present day and night (the logic stays unchanged).
    skulltulas_always_present: bool = False
    # Non-blocking HUD item toasts & first-time heart/magic freeze suppression (omitted while True).
    in_game_toasts: bool = True
    custom_rupee_replacements: dict[str, list[str]] = field(default_factory=dict)
    categories: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(CATEGORIES, False))
    full: dict | None = None
    # Archipelago patch (``.aprmk`` content): the placements come from a multiworld.
    archipelago: dict | None = None

    def __post_init__(self):
        # Complete-mode options are normalized once, when the settings are made (defaults
        # filled in, lists in canonical order): validate() and to_dict() only read them.
        if isinstance(self.full, dict):
            self.full = rando_options.validate(self.full)
        if isinstance(self.custom_rupee_replacements, dict):
            self.custom_rupee_replacements = {
                key: [values] if isinstance(values, str) else values
                for key, values in self.custom_rupee_replacements.items()}

    def validate(self):
        """Raise ValueError unless the settings are consistent; returns ``self`` unchanged."""
        if not isinstance(self.seed, str) or not self.seed.strip() or len(self.seed) > 256:
            raise ValueError('The seed must be a non-empty text of at most 256 characters.')
        for name in ('randomize_chests', 'avoid_vanilla', 'open_forest', 'in_game_toasts') + OPTIONAL_SKIPS:
            if type(getattr(self, name)) is not bool:
                raise ValueError(f'{name} must be a boolean.')
        for name, allowed in [('pool', set(POOL)), ('excluded_checks', {str(h) for h in CHESTS})]:
            values = getattr(self, name)
            if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
                raise ValueError(f'{name} must be a list of texts.')
            if len(values) != len(set(values)) or not set(values) <= allowed:
                raise ValueError(f'{name} holds an unknown or duplicate value.')
        if (not isinstance(self.categories, dict) or set(self.categories) - set(CATEGORIES)
                or any(type(v) is not bool for v in self.categories.values())):
            raise ValueError('Unknown categories or non-boolean values.')
        if self.full is not None:
            full = rando_options.validate(self.full)
            if self.randomize_chests or self.categories.get('world_chests'):
                raise ValueError('The full randomizer handles every chest: disable the four Kokiri '
                                 'chests and the Ordinary chests category.')
            overlap = [CATEGORIES[name] for name, option, off in (
                ('pots', 'shuffle_pots', 'off'), ('bushes', 'shuffle_bushes', False), ('rocks', 'shuffle_rocks', False),
                ('trees', 'shuffle_trees', False),
                ('signs', 'shuffle_signs', False))
                if self.categories.get(name) and full.get(option, off) != off]
            if overlap:
                raise ValueError('These categories are already shuffled as checks by the full randomizer: '
                                 + ', '.join(overlap) + '. Untick the matching cosmetic category.')
        if self.archipelago is not None:
            from oot_rando.archipelago.bridge import check_patch
            check_patch(self.archipelago)
            patch_options = dict(self.archipelago['options'])
            patch_options.setdefault('spiritual_stones', rando_options.UNRECORDED['spiritual_stones'])
            if self.full is None or self.full != rando_options.validate(patch_options):
                raise ValueError('The full randomizer options must be those of the Archipelago patch.')
            if self.open_forest != self.archipelago['open_forest']:
                raise ValueError('"Open the way" must match the Archipelago patch.')
        if self.randomize_chests:
            for ident, original in CHESTS.items():
                if str(ident) not in self.excluded_checks and not [v for v in self.pool if not self.avoid_vanilla or v != original]:
                    raise ValueError('The pool cannot fill every active chest.')
        self._validate_economy()
        if not (self.full is not None or any(self.categories.values()) or self.open_forest
                or any(getattr(self, name) for name in OPTIONAL_SKIPS)
                or (self.randomize_chests and len(self.excluded_checks) < len(CHESTS))):
            raise ValueError('Enable at least one option or chest to randomize to generate a mod.')
        return self

    def _validate_economy(self):
        from oot_rando.patching import item_replacements as economy
        if not isinstance(self.custom_rupee_replacements, dict):
            raise ValueError('Custom rupee replacements must be a dictionary.')
        for source, targets in self.custom_rupee_replacements.items():
            if source not in economy.CUSTOM_RUPEE_SOURCES:
                raise ValueError(f'Unknown custom rupee source: {source!r}.')
            if (not isinstance(targets, list)
                    or any(item not in economy.CUSTOM_RUPEE_TARGETS for item in targets)):
                raise ValueError(f'Unknown or invalid custom rupee replacement for {source!r}: {targets!r}.')
            if len(set(targets)) != len(targets):
                raise ValueError(f'Duplicate items found in custom rupee replacement for {source!r}.')
        if not isinstance(self.economy_preset, str):
            raise ValueError('Unknown Economy preset.')
        rules = economy.economy_replacements(self.economy_preset, self.custom_rupee_replacements)
        if self.economy_preset == economy.DEFAULT_ECONOMY_PRESET:
            return
        if self.full is None or self.archipelago is not None:
            raise ValueError('Rupee Mania needs the complete randomizer, without Archipelago.')
        if not economy.keeps_rupee_income(rules):
            raise ValueError('Keep a source of rupees: green, blue and red rupees cannot all be replaced.')

    def validate_supported(self):
        self.validate()
        if self.randomize_chests and any(name not in PRUDENT_POOL for name in self.pool):
            raise ValueError('Rewards other than rupees are disabled in the first prudent release. Use the prudent profile.')
        if self.full is not None:
            rando_options.validate(self.full, supported_only=True)
        pending = [CATEGORIES[name] for name, enabled in self.categories.items() if enabled and name not in SAFE_CATEGORIES]
        if pending:
            raise ValueError('Adapters still to be written for: ' + ', '.join(pending)
                             + '. Settings can be exported; no partial seed is produced.')
        return self

    def to_dict(self):
        """The recorded form of the settings: the manifest stores it and the seed identity
        (:func:`settings_identity`) hashes it, so its shape is frozen (tests/test_seed_identity.py).

        Omitted to keep the identity of earlier seeds: ``full`` and ``archipelago`` while
        unset, the ``OPTIONAL_SKIPS`` while false, and the complete-mode options that
        ``rando_options.recorded`` leaves out. Lists are sorted. Never changes ``self``."""
        self.validate()
        from oot_rando.patching.item_replacements import DEFAULT_ECONOMY_PRESET
        recorded = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name in ('full', 'archipelago') and value is None:
                continue
            if f.name in OPTIONAL_SKIPS and not value:
                continue
            if f.name == 'in_game_toasts' and value is True:
                continue
            if f.name == 'economy_preset' and value == DEFAULT_ECONOMY_PRESET:
                continue
            if f.name == 'custom_rupee_replacements' and not value:
                continue
            if f.name in ('pool', 'excluded_checks'):
                value = sorted(value)
            elif f.name == 'categories':
                value = {name: value.get(name, False) for name in sorted(CATEGORIES)
                         if name != 'signs' or value.get(name, False)}
            elif f.name == 'full':
                value = dict(sorted(rando_options.recorded(rando_options.validate(value)).items()))
            recorded[f.name] = value
        return recorded

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise ValueError('Unknown settings or invalid format.')
        value = dict(value)
        for dropped in DROPPED_SKIPS:
            value.pop(dropped, None)
        for legacy, current in LEGACY_SKIPS.items():
            if legacy in value:
                enabled = value.pop(legacy)
                if type(enabled) is not bool:
                    raise ValueError(f'{legacy} must be a boolean.')
                value[current] = bool(value.get(current, False)) or enabled
        if set(value) - {f.name for f in fields(cls)}:
            raise ValueError('Unknown settings or invalid format.')
        if 'seed' not in value:
            raise ValueError('The seed is required.')
        if isinstance(value.get('categories'), dict):
            value['categories'] = dict(value['categories'])
            value['categories'].setdefault('signs', False)
        if isinstance(value.get('full'), dict):
            value['full'] = dict(value['full'])
            value['full'].setdefault('spiritual_stones', rando_options.UNRECORDED['spiritual_stones'])
        return cls(**value).validate()


def settings_from_patch(patch, skulltulas_always_present=False, in_game_toasts=True):
    """Application settings that build the mod of this patch (full randomizer only, skips on).

    ``skulltulas_always_present`` and ``in_game_toasts`` only change this game (no placement): local choices.
    """
    check_patch(patch)
    options = dict(patch['options'])
    options.setdefault('spiritual_stones', rando_options.UNRECORDED['spiritual_stones'])
    seed = f'AP {patch.get("seed_name", "")} {patch.get("slot_name", "")}'.strip()[:256]
    return Settings(seed=seed, randomize_chests=False, open_forest=bool(patch['open_forest']),
                    categories=dict.fromkeys(CATEGORIES, False), full=options,
                    archipelago=patch, skulltulas_always_present=bool(skulltulas_always_present),
                    in_game_toasts=bool(in_game_toasts),
                    auto_skip_cutscenes=bool(options.get('auto_skip_cutscenes', False)),
                    **dict.fromkeys(SKIP_OPTIONS, True)).validate()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def settings_identity(settings, generator_version=GENERATOR_VERSION, adapter_version=ADAPTER_VERSION):
    recorded = settings.to_dict()
    recorded.pop('in_game_toasts', None)
    return sha256(_canonical({'generator': generator_version, 'adapter': adapter_version,
                              'settings': recorded}))


def placements_for(settings):
    """Complete map, including original values for excluded/disabled checks."""
    settings.validate()
    key = bytes.fromhex(settings_identity(settings))
    counter = 0
    result = dict(CHESTS)
    if settings.randomize_chests:
        for ident in sorted(CHESTS):
            if str(ident) in settings.excluded_checks:
                continue
            choices = sorted(v for v in settings.pool if not settings.avoid_vanilla or v != CHESTS[ident])
            limit = (1 << 256) - ((1 << 256) % len(choices))
            while True:
                sample = int.from_bytes(hashlib.sha256(key + counter.to_bytes(8, 'big')).digest(), 'big')
                counter += 1
                if sample < limit:
                    result[ident] = choices[sample % len(choices)]
                    break
    return result


def source_reader(nup, members, sources):
    """``read(path, expected_sha256=None)``: a resource of the game; its hash is recorded in ``sources``."""
    def read(path, expected=None):
        data = nup.read(members[path])
        sources[path] = sha256(data)
        if expected and sources[path] != expected:
            raise ValueError(f'Unexpected source resource: {path}')
        return data
    return read


_DICT_CACHE: dict[tuple[int, bytes, bytes], zstd.ZstdCompressionDict] = {}
_RECOMPRESS_CACHE: dict[tuple[int, int, bytes], zstd.ZstdCompressor] = {}
_RECOMPRESS_PLAIN = zstd.ZstdCompressor(level=10)


def _cached_compression_dict(raw_dict: bytes) -> zstd.ZstdCompressionDict:
    key = (len(raw_dict), raw_dict[:32], raw_dict[-16:])
    cdict = _DICT_CACHE.get(key)
    if cdict is None:
        cdict = zstd.ZstdCompressionDict(raw_dict)
        if len(_DICT_CACHE) >= 64:
            _DICT_CACHE.clear()
        _DICT_CACHE[key] = cdict
    return cdict


def recompress(raw, original, dictionaries_):
    """Compress ``raw`` with the dictionary of the resource it replaces, and check the round trip."""
    ident = zstd.get_frame_parameters(original).dict_id
    if not ident:
        compressor = _RECOMPRESS_PLAIN
    else:
        matched_bytes = []
        for v in dictionaries_.values():
            cdict = _cached_compression_dict(v)
            if cdict.dict_id() == ident:
                matched_bytes.append((v, cdict))
        if len(matched_bytes) != 1:
            raise ValueError('Compression dictionary ambiguous or missing.')
        dict_raw, cdict = matched_bytes[0]
        cache_key = (ident, len(dict_raw), dict_raw[:32])
        compressor = _RECOMPRESS_CACHE.get(cache_key)
        if compressor is None:
            compressor = zstd.ZstdCompressor(level=10, dict_data=cdict)
            if len(_RECOMPRESS_CACHE) >= 64:
                _RECOMPRESS_CACHE.clear()
            _RECOMPRESS_CACHE[cache_key] = compressor
    encoded = compressor.compress(raw)
    if decompress(encoded, dictionaries_) != raw:
        raise ValueError('Recompression check failed.')
    return encoded


def complete_event_info(extra_raw, nup, members, d, read):
    """Events load only the external sub-flows listed for them: a changed flow that
    calls a new flowchart (the Deku Tree gift's Dm_SY_GetInEvent) gets it listed.

    Updates ``extra_raw`` in place and returns the summary of what was added."""
    from oot_rando.patching.event_info import (GAME_ANALYZED_EVENT_INFO, add_child_events,
                                                add_subflow_dependencies, flow_name, flow_path,
                                                new_subflows, new_transitions)
    skips = {}
    changed_flows = {flow_name(p): raw for p, raw in extra_raw.items() if flow_name(p)}
    vanilla_cache = {}

    def vanilla_flow(name):
        if name not in vanilla_cache:
            path = flow_path(name)
            vanilla_cache[name] = decompress(nup.read(members[path]), d) if path in members else None
        return vanilla_cache[name]
    added_calls = new_subflows(changed_flows, vanilla_flow)
    current_named = lambda name: changed_flows.get(name) or vanilla_flow(name)
    if added_calls:
        extra_raw[GAME_ANALYZED_EVENT_INFO], skips['subflow_dependencies'] = add_subflow_dependencies(
            decompress(read(GAME_ANALYZED_EVENT_INFO), d), Byml(decompress(read(EVENT_SETTINGS), d)).root,
            added_calls, current_named)
    # Same for the events a changed flow now starts by EventTransition (the ocarina
    # guide's Dm_SY_Ocarina after every item get).
    added_events = new_transitions(changed_flows, vanilla_flow)
    if added_events:
        info_source = extra_raw.get(GAME_ANALYZED_EVENT_INFO) or decompress(read(GAME_ANALYZED_EVENT_INFO), d)
        extra_raw[GAME_ANALYZED_EVENT_INFO], skips['child_events'] = add_child_events(
            info_source, Byml(decompress(read(EVENT_SETTINGS), d)).root, added_events, current_named)
    return skips


def compress_changed(extra_raw, files, growths, read, d):
    """Recompress edited resources into ``files``; ``growths`` records how much each one grew.

    A pack's grown files are recorded too (largest growth over the packs sharing a file)
    when the game's RESTBL allots them an entry of their own."""
    rest_raw = decompress(read(RESTBL), d)
    for path, raw in sorted(extra_raw.items()):
        source = read(path)
        if not path.endswith('.zs'):       # stored uncompressed in the game (logic modules)
            growths[path] = max(len(raw) - len(source), 0)
            files[path] = raw
            continue
        plain = decompress(source, d)
        growths[path] = max(len(raw) - len(plain), 0)
        files[path] = recompress(raw, source, d)
        if path.endswith('.pack.zs'):
            for member, growth in pack_member_growths(plain, raw).items():
                if allocation(rest_raw, member) is not None:
                    growths[member] = max(growths.get(member, 0), growth)


def grow_resource_table(files, growths, new_sizes, read, d):
    """Make room in the resource size table (RESTBL) for grown or new resources.

    Writes the new table into ``files`` and returns the changed allocations."""
    if not (any(growths.values()) or new_sizes):
        return []
    rest_source = read(RESTBL)
    rest, allocations = grow_resources(decompress(rest_source, d), growths)
    if new_sizes:
        rest, added = add_resources(rest, new_sizes)
        allocations += added
    files[RESTBL] = recompress(rest, rest_source, d)
    return allocations


def publish_mod(output, files, documents, finish=None):
    """Write a mod folder atomically: ``romfs/<path>`` for ``files``, then ``documents``
    (name to bytes or text), then whatever ``finish(staging)`` adds. ``output`` must not exist."""
    import os
    from oot_rando.path_safety import fs_path, validate_file_path
    output = Path(output)
    os.makedirs(fs_path(output.parent), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".oot-stage-", dir=fs_path(output.parent)) as temporary:
        staging = Path(temporary) / "ready"
        os.makedirs(fs_path(staging), exist_ok=True)
        for path, data in files.items():
            validate_file_path(output / "romfs" / path, label="Generated game resource")
            destination = staging / "romfs" / path
            os.makedirs(fs_path(destination.parent), exist_ok=True)
            with open(fs_path(destination), "wb") as f_out:
                f_out.write(data)
        for name, data in documents.items():
            validate_file_path(output / name, label="Generated seed document")
            doc_dst = staging / name
            if isinstance(data, bytes):
                with open(fs_path(doc_dst), "wb") as f_out:
                    f_out.write(data)
            else:
                with open(fs_path(doc_dst), "w", encoding="utf-8") as f_out:
                    f_out.write(data)
        if finish:
            finish(staging)
        staging.rename(output)


def json_document(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def generate(nup_path, output, settings, progress=None, save_seed_id=None, saves_from=None):
    """Publish a complete new mod directory, never install or modify a game/save.

    ``save_seed_id``: an earlier seed of the same Archipelago slot whose saves this one
    continues (its save marker is kept); by default the seed binds its own saves.
    ``saves_from``: oldest application version these saves may come from, when the seed
    replaces an older one (randomizer/save_patch.py, ``saves_from``)."""
    from oot_rando.path_safety import validate_path_headroom
    settings.validate_supported()
    from oot_rando.patching import item_replacements
    rules = item_replacements.economy_replacements(settings.economy_preset, settings.custom_rupee_replacements)
    raw_cache: dict[str, bytes] | None = {} if rules else None
    output = Path(output)
    if output.exists():
        raise ValueError("The output folder already exists. Choose a new folder.")
    validate_path_headroom(output, max_relative_len=70, label="Output seed folder", enforce_win_classic=False)
    report = progress or (lambda message: None)
    report('Checking the game and the settings…')
    nup = Nup(nup_path)
    try:
        check_supported_game(nup)
        d = dictionaries(nup)
        members = effective_members(nup)
        files, sources = {}, {}

        read = source_reader(nup, members, sources)

        def compress(path, raw, original):
            files[path] = recompress(raw, original, d)

        placements = placements_for(settings)
        raw_maps = {}
        world = {'checks': [], 'placements': [], 'coverage': {}}
        if any(settings.categories.values()):
            report('Randomizing the selected categories…')
            world = build_world(nup, d, settings.categories, settings_identity(settings), settings.avoid_vanilla,
                                report, raw_cache=raw_cache)
            raw_maps.update(world['raw_maps'])
            sources.update(world['sources'])
        full = None
        extra_raw, new_files = {}, {}
        if settings.full is not None:
            full, extra_raw, new_files = _build_full(
                nup, d, members, settings, raw_maps, sources, read, report, raw_cache=raw_cache)
        chests = []
        active = settings.randomize_chests and len(settings.excluded_checks) < len(CHESTS)
        if active or settings.open_forest:
            source = read(MAP, DYNAMIC_SOURCE_SHA256)
            raw = raw_maps.get(MAP, decompress(source, d))
            if active:
                report('Composing chest rewards…')
                for reward in sorted(set(placements.values())):
                    pack = sarc(decompress(nup.read(nup.latest(f'romfs/Pack/Actor/{reward}.pack.zs')), d))
                    Byml(pack[f'Actor/{reward}.engine__actor__ActorParam.bgyml'])
                raw, chests = patch_map(raw, placements)
                # One logical check must have the same reward in both native ages.
                adult_source = read(ADULT_MAP)
                adult_raw = raw_maps.get(ADULT_MAP, decompress(adult_source, d))
                raw_maps[ADULT_MAP], _ = patch_map(adult_raw, placements)
            if settings.open_forest:
                report('Opening the way to Hyrule and fixing collision…')
                static_source = read(STATIC, STATIC_SOURCE_SHA256)
                static, raw = patch_forest(raw_maps.get(STATIC, decompress(static_source, d)), raw)
                raw_maps[STATIC] = static
                physics_source = read(PHYSICS)
                physics, _ = patch_baked_wall(decompress(physics_source, d))
                compress(PHYSICS, physics, physics_source)
            raw_maps[MAP] = raw
        if settings.skulltulas_always_present:
            report('Night skulltulas present day and night…')
            nocturnal = 0
            for path in NOCTURNAL_SKULLTULA_MAPS:
                current = raw_maps[path] if path in raw_maps else decompress(read(path), d)
                edits = nocturnal_skulltula_edits(Byml(current).root)
                if edits:
                    raw_maps[path], nocturnal = patch_strings(current, edits), nocturnal + len(edits)
            if not nocturnal:
                raise ValueError('Night skulltulas not found in the maps.')
            # The map logic deletes them by day: that delete input becomes false.
            extra_raw[NIGHT_SKULLTULA_MODULE], _ = keep_night_skulltulas_by_day(
                extra_raw.get(NIGHT_SKULLTULA_MODULE) or read(NIGHT_SKULLTULA_MODULE))
        # Always on: a "Save Warp" button in the pause menu's System tab (patching/save_warp.py).
        report('Save Warp button in the pause menu…')
        from oot_rando.patching.save_warp import patch_save_warp
        extra_raw.update(patch_save_warp(
            lambda path: extra_raw.get(path) or read(path),
            sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m),
            lambda path: extra_raw.get(path) or decompress(read(path), d)))
        from oot_rando.game.tracking_metadata import GAMEDATA, add_saved_flags, build_tracking, reward_label
        from oot_rando.patching.soul_adapter import murmur3
        marker_name = SEED_MARKER_PREFIX + (save_seed_id or settings_identity(settings))
        if settings.full is not None:
            report('Opening the full Kokiri shop…')
            if settings.full.get('shuffle_npc_souls', 'off') == 'off':
                open_kokiri_shop_maps(raw_maps, read, d)
            released = 0
            for path in KOKIRI_SHOP_PACKS:
                current = extra_raw.get(path)
                if current is None:
                    current = decompress(read(path), d)
                patched, count = release_kokiri_shop_goods(current)
                if count:
                    extra_raw[path], released = patched, released + count
            if not released:
                raise ValueError('Kokiri shop sale conditions not found.')
            # The bomb bag can come before the Goron Bracelet: bombs must not need it.
            freed = 0
            for path in BOMB_LIFT_PACKS:
                current = extra_raw.get(path)
                if current is None:
                    current = decompress(read(path), d)
                patched, count = free_bomb_lift(current)
                if count:
                    extra_raw[path], freed = patched, freed + count
            if not freed:
                raise ValueError('Bomb lift parameter not found.')
            # The bomb bag can come before the Goron Bracelet: Link's bombs break the
            # Dodongo's Cavern boulder, not only the bomb flower (raw file, not compressed).
            extra_raw[DC_BOULDER_MODULE], dc_boulder = let_bombs_break_dc_boulder(
                extra_raw.get(DC_BOULDER_MODULE) or read(DC_BOULDER_MODULE))
            # Items found in any order: a refill scrub may have no good Link can use yet.
            extra_raw[SCRUB_FLOW], scrub_goods = keep_one_scrub_good(
                extra_raw.get(SCRUB_FLOW) or decompress(read(SCRUB_FLOW), d))
            # The Fairy Ocarina can come before the Deku Tree: it gets the vanilla
            # ocarina guide (normally shown in Hyrule Field after the bridge) on item get.
            extra_raw[ACTION_GUIDE_FLOW], ocarina_guide = ocarina_guide_on_get(
                extra_raw.get(ACTION_GUIDE_FLOW) or decompress(read(ACTION_GUIDE_FLOW), d))
            if full.get('key_items'):
                # Key rings / dungeon boss keys: applied at the end of every item get.
                from oot_rando.patching.key_adapter import add_key_hook
                extra_raw[ACTION_GUIDE_FLOW], key_hook = add_key_hook(extra_raw[ACTION_GUIDE_FLOW],
                                                                      full['key_items'])
            if full.get('fake_traps'):
                # Fake item traps: Link is frozen once a trap is got (patching/fake_traps.py).
                from oot_rando.patching.fake_traps import add_trap_hook
                extra_raw[ACTION_GUIDE_FLOW], trap_hook = add_trap_hook(extra_raw[ACTION_GUIDE_FLOW],
                                                                        full['fake_traps'])
            if full['progressive']['actors']:
                # Progressive tokens: the next level, at the start of every item get.
                from oot_rando.patching.progressive import add_converter
                extra_raw[ACTION_GUIDE_FLOW], progressive_converter = add_converter(
                    extra_raw[ACTION_GUIDE_FLOW], full['progressive']['actors'])
            # Elemental arrows found before the Fairy Bow stay in Key Items until Bow is owned.
            from oot_rando.patching import bow_gated_arrows
            extra_raw[ACTION_GUIDE_FLOW], bow_gate_report = bow_gated_arrows.add_bow_gate(
                extra_raw.get(ACTION_GUIDE_FLOW) or decompress(read(ACTION_GUIDE_FLOW), d))
            # The Kokiri Sword chest no longer hands over (and equips) the sword
            # through its cutscene whatever it contains.
            extra_raw[SWORD_CHEST_FLOW], sword_chest = skip_kokiri_sword_cutscene(
                extra_raw.get(SWORD_CHEST_FLOW) or decompress(read(SWORD_CHEST_FLOW), d))
            # Story locks broken by items found in any order (patching/story_fixes.py).
            from oot_rando.patching import story_fixes
            story = {}
            from oot_rando.patching import lost_dog
            extra_raw[lost_dog.CHALLENGES], story['lost_dog_quest'] = lost_dog.quest_from_start(
                extra_raw.get(lost_dog.CHALLENGES) or decompress(read(lost_dog.CHALLENGES), d))
            from oot_rando.patching import gerudo_fortress
            # The carpenters can be rescued at any Spirit quest step (patching/gerudo_fortress.py).
            extra_raw[lost_dog.CHALLENGES], story['spirit_carpenters'] = gerudo_fortress.carpenters_at_every_step(
                extra_raw[lost_dog.CHALLENGES])
            story['gerudo_membership'] = {}
            for path, fix in gerudo_fortress.resource_fixes():
                extra_raw[path], story['gerudo_membership'][path] = fix(
                    extra_raw.get(path) or (decompress(read(path), d) if path.endswith('.zs') else read(path)))
            stones = story_fixes.escape_stones(settings.full)
            from oot_rando.patching import link_goron
            extra_raw[link_goron.SCHEDULES], story['link_goron_rolling'] = link_goron.stunnable_before_intro(
                extra_raw.get(link_goron.SCHEDULES) or decompress(read(link_goron.SCHEDULES), d))
            npc_gifts = {}
            for key, location in (('goron', 'GC Rolling Goron as Adult'), ('zora', 'ZD King Zora Thawed'),
                                  ('big_poes', 'Market 10 Big Poes'), ('potion_bottle', 'Market Potion Shop Bottle')):
                gid = 'npc#' + location
                placement = next((p for p in full['placements'] if p['id'] == gid), None)
                if placement:
                    npc_gifts[key] = {'actor': placement['after'], 'flag': full['matches'][gid]['tracking_flag']}
            if npc_gifts:
                story['npc_gifts'] = npc_gifts
            for path, key, fix in story_fixes.flow_fixes(stones, npc_gifts):
                extra_raw[path], story[key] = fix(extra_raw.get(path) or decompress(read(path), d))
            # Preserve the cutscene and its tracking, without re-adding a held Ocarina.
            ocarina_guards = {}
            for path, event_name, _ in story_fixes.OCARINA_CUTSCENE_ADDS:
                current = extra_raw.get(path) or decompress(read(path), d)
                actor = story_fixes.ocarina_add_actor(current, event_name)
                if actor is not None:
                    extra_raw[path], ocarina_guards[path] = story_fixes.guard_duplicate_ocarina(
                        current, event_name, actor)
            if ocarina_guards:
                story['ocarina_guards'] = ocarina_guards
            forging_skips = None
            if full.get('forging'):
                from oot_rando.catalog import forging as _forging_cat
                from oot_rando.patching import forging_adapter
                active_recipes = _forging_cat.active_recipes(settings.full)
                forging_skips = forging_adapter.patch_smithy_files(
                    extra_raw,
                    members,
                    lambda path: extra_raw.get(path) or decompress(read(path), d),
                    active_recipes,
                    cost_tier=full['forging']['cost_tier'],
                    membership_card=full['forging']['membership_card'],
                )
                forging_skips.update({
                    'parts': list(full['forging']['parts']),
                    'adult_bunny_hood': full['forging']['adult_bunny_hood'],
                })
            # Kaepora's first field arrival never plays (its effects are set at the start):
            # its quest step follows the Deku Tree escape instead (patching/owl_advice.py).
            from oot_rando.patching import owl_advice
            from oot_rando.patching.quest_guard import CHALLENGES, challenge_steps
            extra_raw[owl_advice.ESCAPE_FLOW], story['owl_field_step'] = owl_advice.field_step_after_escape(
                extra_raw.get(owl_advice.ESCAPE_FLOW) or decompress(read(owl_advice.ESCAPE_FLOW), d),
                challenge_steps(decompress(read(CHALLENGES), d)))
            # Full bottles (Ruto's Letter...) on a shelf need no empty bottle (patching/shop_bottles.py).
            from oot_rando.patching.shop_bottles import DISPLAY_SHOP_FLOW, patch_display_shop
            extra_raw[DISPLAY_SHOP_FLOW], story['shop_full_bottles'] = patch_display_shop(
                extra_raw.get(DISPLAY_SHOP_FLOW) or decompress(read(DISPLAY_SHOP_FLOW), d))
            from oot_rando.patching.quest_guard import CHALLENGES as CHALLENGE_TABLE
            from oot_rando.patching import child_castle_skip
            if child_castle_skip.enabled(settings.full):
                # Child Hyrule Castle skipped: its requests never move the quests back.
                from oot_rando.patching.quest_guard import challenge_steps
                castle_steps = challenge_steps(decompress(read(CHALLENGE_TABLE), d))
                story['child_castle'] = {}
                # The castle Talon only while asleep: no awake copy beside the ranch one.
                talon_map = child_castle_skip.CASTLE_TALON_MAP
                raw_maps[talon_map], talon_index = child_castle_skip.hide_awake_castle_talon(
                    raw_maps.get(talon_map) or decompress(read(talon_map), d))
                story['castle_talon'] = {'map': talon_map, 'actor': talon_index}
                for path in child_castle_skip.GUARDED_FLOWS:
                    extra_raw[path], story['child_castle'][path] = child_castle_skip.guard_flow(
                        path, extra_raw.get(path) or decompress(read(path), d), castle_steps)
                # The Kokiri stay as before the Deku Tree's death until it dies.
                schedules, talks = child_castle_skip.kokiri_paths(members)
                story['child_castle_kokiri'] = {}
                for path in schedules:
                    raw, count = child_castle_skip.kokiri_schedule(extra_raw.get(path) or read(path))
                    if count:
                        extra_raw[path] = raw
                        story['child_castle_kokiri'][path] = count
                for path in talks:
                    raw, changed = child_castle_skip.kokiri_talk(extra_raw.get(path) or decompress(read(path), d))
                    if changed:
                        extra_raw[path] = raw
                        story['child_castle_kokiri'][path] = changed
                if not story['child_castle_kokiri']:
                    raise ValueError('No Kokiri state waiting for Zelda found.')
                # The village Saria is not deleted at once by her map module.
                saria = child_castle_skip.SARIA_MODULE
                extra_raw[saria], story['child_castle_saria'] = child_castle_skip.saria_waits_for_deku_tree(
                    extra_raw.get(saria) or read(saria))
            # First arrivals (area presentations) never move a quest back.
            arrival_flows, story['first_arrivals'] = story_fixes.keep_first_arrivals_forward(
                lambda path: extra_raw.get(path) or decompress(read(path), d),
                decompress(read(CHALLENGE_TABLE), d))
            extra_raw.update(arrival_flows)
            # Adult Link is no longer stopped by an invisible wall at Zora's River mouth.
            river = raw_maps.get(story_fixes.ZORA_RIVER_MAP) or decompress(read(story_fixes.ZORA_RIVER_MAP), d)
            wall_edits, wall_actors = story_fixes.zora_river_wall_edits(Byml(river).root)
            raw_maps[story_fixes.ZORA_RIVER_MAP] = patch_strings(river, wall_edits)
            story['zora_river_wall'] = {'map': story_fixes.ZORA_RIVER_MAP, 'actors': wall_actors,
                                        'presence': story_fixes.ZORA_RIVER_WALL_PRESENCE}
            # Same walls in the child map, adult-only there.
            child_river = (raw_maps.get(story_fixes.ZORA_RIVER_CHILD_MAP)
                           or decompress(read(story_fixes.ZORA_RIVER_CHILD_MAP), d))
            wall_edits, wall_actors = story_fixes.zora_river_child_wall_edits(Byml(child_river).root)
            raw_maps[story_fixes.ZORA_RIVER_CHILD_MAP] = patch_strings(child_river, wall_edits)
            story['zora_river_child_wall'] = {'map': story_fixes.ZORA_RIVER_CHILD_MAP, 'actors': wall_actors,
                                              'presence': story_fixes.ZORA_RIVER_WALL_PRESENCE,
                                              'negation': True}
            # Adult Link can longshot onto the Lake Hylia island tree before the Water Temple.
            lake = raw_maps.get(story_fixes.LAKE_TREE_MAP) or decompress(read(story_fixes.LAKE_TREE_MAP), d)
            tree_edits, tree_actor = story_fixes.lake_tree_wall_edits(Byml(lake).root)
            raw_maps[story_fixes.LAKE_TREE_MAP] = patch_strings(lake, tree_edits)
            story['lake_tree_wall'] = {'map': story_fixes.LAKE_TREE_MAP, 'actor': tree_actor,
                                       'presence': story_fixes.LAKE_TREE_WALL_PRESENCE_ENTRY['FlagName']}
            # The open Bombchu door also needs its vendor/music and no closed sign.
            story['bombchu_shop_actors'] = {}
            for path in story_fixes.BOMBCHU_SHOP_ACTORS:
                market = raw_maps.get(path) or decompress(read(path), d)
                edits, details = story_fixes.bombchu_shop_actor_edits(Byml(market).root, path)
                raw_maps[path] = patch_strings(market, edits)
                story['bombchu_shop_actors'][path] = details
            # Adult Link can put the Master Sword back before the Forest Temple (raw file).
            extra_raw[story_fixes.PEDESTAL_MODULE], story['pedestal'] = story_fixes.pedestal_after_first_adult_arrival(
                extra_raw.get(story_fixes.PEDESTAL_MODULE) or read(story_fixes.PEDESTAL_MODULE))
            extra_raw[story_fixes.LIGHT_ARROWS_MODULE], story['light_arrows_medallions'] = story_fixes.light_arrows_on_medallions(
                extra_raw.get(story_fixes.LIGHT_ARROWS_MODULE) or read(story_fixes.LIGHT_ARROWS_MODULE))
            extra_raw[story_fixes.PRELUDE_MODULE], story['prelude_medallion'] = story_fixes.prelude_on_forest_medallion(
                extra_raw.get(story_fixes.PRELUDE_MODULE) or read(story_fixes.PRELUDE_MODULE))
            # Sheik in Kakariko: keep ordinary arrivals without the NPC soul.
            from oot_rando.patching import npc_soul_triggers
            nocturne_soul = npc_soul_triggers.nocturne_flag(settings.full, full['souls']['items'])
            extra_raw[GAMEDATA], story['kakariko_burning_medallions'] = story_fixes.kakariko_burning_on_medallions(
                extra_raw.get(GAMEDATA) or decompress(read(GAMEDATA), d), nocturne_soul)
            # The temple Sheik no longer stands in front of the pedestal between his scenes.
            extra_raw[GAMEDATA], story['sheik_temple'] = story_fixes.sheik_temple_expression(extra_raw[GAMEDATA])
            extra_raw[story_fixes.SHEIK_TEMPLE_MODULE], _ = story_fixes.sheik_leaves_the_pedestal(
                extra_raw.get(story_fixes.SHEIK_TEMPLE_MODULE) or read(story_fixes.SHEIK_TEMPLE_MODULE))
            # Scenes no longer required: the Water Temple gate (Serenade), the Door of Time
            # (Zelda's escape) and the rainbow bridge (Zelda's revelation).
            # The bridge as drawn for the seed (a random mode or count: full_randomizer).
            bridge = rando_options.drawn_bridge(full['options'])
            extra_raw[GAMEDATA], story['scene_conditions'] = story_fixes.scene_expressions(extra_raw[GAMEDATA], bridge)
            story['bridge'] = bridge if isinstance(bridge, str) else list(bridge)
            extra_raw[GAMEDATA], story['gerudo_card_conditions'] = gerudo_fortress.membership_expressions(extra_raw[GAMEDATA])
            # The altar rejects the song before the opening flow can run unless
            # its native invalid-condition is updated too.
            extra_raw[GAMEDATA], story['door_song_condition'] = story_fixes.door_song_condition(
                extra_raw[GAMEDATA], rando_options.stored_value(settings.full, 'door_of_time_requirement'))
            for path, key, fix in story_fixes.scene_module_fixes():
                extra_raw[path], story[key] = fix(extra_raw.get(path) or read(path))
            # World sensors can request NPC scenes even when their NPC is absent.
            npc_triggers = npc_soul_triggers.trigger_plan(settings.full, full['souls']['items'])
            if npc_triggers:
                for path, flag in npc_triggers.items():
                    extra_raw[path] = npc_soul_triggers.patch_trigger(extra_raw.get(path) or read(path), path, flag)
                story['npc_soul_triggers'] = npc_triggers
            # Zelda's escape on the stones held, checked at every item get.
            extra_raw[ACTION_GUIDE_FLOW], story['zelda_escape_item_get'] = story_fixes.zelda_escape_on_item_get(
                extra_raw[ACTION_GUIDE_FLOW], stones)
            # The clock runs before Zelda (Impa's send-off flag set at the start).
            story['clock'] = story_fixes.CLOCK_FLAG
            # Zones open from the start, kept open (patching/world_openings.py).
            from oot_rando.patching.world_openings import OPENINGS, apply_openings
            options = full.get('options') or {}
            if (any(options.get(option) == value for option, value, _ in OPENINGS)
                    or rando_options.escape_requirement(options) == 'song'):
                from oot_rando.patching.quest_guard import CHALLENGES
                extra_raw[GAMEDATA], opened_flows, story['openings'] = apply_openings(
                    options, lambda path: extra_raw.get(path) or decompress(read(path), d),
                    extra_raw.get(GAMEDATA) or decompress(read(GAMEDATA), d),
                    decompress(read(CHALLENGES), d),
                    lambda path: extra_raw.get(path) or read(path))
                extra_raw.update(opened_flows)
        gamedata_source = extra_raw.get(GAMEDATA)
        if gamedata_source is None:
            gamedata_source = decompress(read(GAMEDATA), d)
        goal_name = GOAL_MARKER_PREFIX + settings_identity(settings) if settings.archipelago is not None else None
        # Great Fairies: one saved flag each, set by her reward (patching/story_fixes.py).
        from oot_rando.patching.story_fixes import dampe_saved_flags, great_fairy_saved_flags
        # Dampé's race: the first prize opened (patching/story_fixes.py).
        fairy_flags = {**great_fairy_saved_flags(), **dampe_saved_flags()} if settings.full is not None else {}
        # Save Warp request (patching/save_warp.py): never true in a save.
        from oot_rando.patching.save_warp import SAVE_WARP_FLAG
        shop_flags = {KOKIRI_SHORT_STOCK_HIDDEN: True} if settings.full is not None else {}
        extra_raw[GAMEDATA] = add_saved_flags(gamedata_source, {marker_name: False, SAVE_WARP_FLAG: False,
                                                                **fairy_flags, **shop_flags,
                                                                **({goal_name: False} if goal_name else {})})
        # Bind a save only when the actual new-game opening completes. A True
        # default would incorrectly bind an old save when its missing flags initialize.
        from oot_rando.patching.event_patch import add_collection_markers
        opening = 'Event/EventFlow/OpeningEvent.bfevfl.zs'
        extra_raw[opening], seed_markers = add_collection_markers(
            decompress(read(opening), d), {'Event3': marker_name})
        # Every seed: "Randomizer" badge under the logo of the main menu (common UI
        # archive) and of the title screen.
        from oot_rando.patching.title_badge import BADGE_FILES, add_title_badge
        title_badge = {}
        for badge_file in BADGE_FILES:
            extra_raw[badge_file], title_badge[badge_file] = add_title_badge(decompress(read(badge_file), d))
        goal_markers = []
        if goal_name:
            # Archipelago goal: set once Ganon's defeat completes the native challenge,
            # just before the ending cutscene (read live by the client: no save follows).
            extra_raw[GOAL_FLOW], goal_markers = add_collection_markers(
                extra_raw.get(GOAL_FLOW) or decompress(read(GOAL_FLOW), d), {GOAL_EVENT: goal_name})
        start_values = {}   # GameData written at the end of the opening (manifest: save migration)
        opening_auto_skip = bool(settings.auto_skip_cutscenes or (settings.full or {}).get('auto_skip_cutscenes'))
        from oot_rando.patching.event_patch import add_start_values
        from oot_rando.patching.key_adapter import check_start_values
        if opening_auto_skip:
            from oot_rando.patching.auto_skip_cutscenes import LINK_HOUSE_START_VALUES
            start_values.update(LINK_HOUSE_START_VALUES)
        if settings.full is not None:
            # Seed bag and quiver (level 1) from the start: the slingshot and the
            # bow can come from any source (a shop slot never grants the bag).
            from oot_rando.patching.event_patch import add_pouch_items
            extra_raw[opening] = add_pouch_items(extra_raw[opening], 'RandoCollected_Event3',
                                                 starting_pouch_items(full))
            # Maps/compasses "start with", keys "removed": dungeon data written at the start.
            from oot_rando.patching.key_adapter import start_dungeon_values
            from oot_rando.patching import area_presentations, child_castle_skip
            castle_skip = child_castle_skip.enabled(settings.full)
            from oot_rando.patching import adult_start
            if adult_start.enabled(settings.full):
                # Before the castle requests: they are chained after the same anchor, ahead of it.
                extra_raw[opening], story['adult_start'] = adult_start.patch_opening(extra_raw[opening])
                arrival = adult_start.ARRIVAL_FLOW
                arrival_raw = extra_raw[arrival] if arrival in extra_raw else decompress(read(arrival), d)
                extra_raw[arrival], story['adult_start']['arrival'] = adult_start.patch_arrival(arrival_raw)
            start_values.update(start_dungeon_values(settings.full))
            start_values.update(story_fixes.story_start_values())
            start_values.update(area_presentations.start_values(opening_auto_skip))
            if opening_auto_skip:
                # One-time map scenes that never arm once their flags are set (auto_skip_cutscenes).
                from oot_rando.patching import auto_skip_cutscenes as _auto_skip
                start_values.update(_auto_skip.start_values())
                story['auto_skip_start'] = sorted(_auto_skip.start_values())
            start_values.update(starting_heart_values(full))
            # Ganon's Castle trials not required start completed (patching/ganon_trials.py).
            from oot_rando.patching import ganon_trials
            start_values.update(ganon_trials.start_values(full['required_trials']))
            if castle_skip:
                start_values.update(child_castle_skip.START_VALUES)
            # Scenes marked played never open their area name frame: mark the area visited.
            visited = area_presentations.with_area_visits(start_values)
            story['area_visits'] = sorted(set(visited) - set(start_values))
            start_values = visited
            if start_values:
                check_start_values(extra_raw[GAMEDATA], start_values)
                extra_raw[opening] = add_start_values(extra_raw[opening], 'RandoCollected_Event3', start_values)
            if castle_skip:
                # Child Hyrule Castle skipped: the quests start where the castle leaves them.
                extra_raw[opening], castle_events = child_castle_skip.add_start_steps(
                    extra_raw[opening], child_castle_skip.start_step_params(
                        lambda p: decompress(read(p), d), door_ready=not stones))
                story['child_castle_start'] = castle_events
            # Big Poes to bring back: the collector's reward threshold (patching/big_poes.py).
            from oot_rando.patching import big_poes
            poe_first, poe_count = rando_options.big_poe_counts(settings.full, settings_identity(settings))
            if (poe_count, poe_first) != (big_poes.VANILLA_COUNT, big_poes.VANILLA_FIRST):
                from oot_rando.game.extra_sources import event_paths
                for path in event_paths(members, big_poes.FLOW):
                    extra_raw[path] = big_poes.patch_flow(
                        extra_raw[path] if path in extra_raw else decompress(read(path), d), poe_count, poe_first)
            # Cuccos to bring back: the cucco lady's pen, its logic module and her lines (patching/cuccos.py).
            from oot_rando.patching import cuccos
            cucco_count = settings.full.get('chicken_count', cuccos.VANILLA_COUNT)
            if cucco_count != cuccos.VANILLA_COUNT:
                from oot_rando.game.extra_sources import event_paths
                flows = event_paths(members, cuccos.FLOW)
                if not flows:
                    raise ValueError('Cucco minigame flow not found.')
                for path in flows:
                    extra_raw[path] = cuccos.patch_flow(
                        extra_raw[path] if path in extra_raw else decompress(read(path), d), cucco_count)
                extra_raw[cuccos.LOGIC_MODULE] = cuccos.patch_logic(
                    extra_raw.get(cuccos.LOGIC_MODULE) or read(cuccos.LOGIC_MODULE), cucco_count)
                for path in cuccos.message_paths(members):
                    extra_raw[path], _ = cuccos.patch_messages(
                        extra_raw.get(path) or decompress(read(path), d), cucco_count)
            # Free scarecrow: the ocarina taken out in his area calls Pierre (patching/free_scarecrow.py).
            if settings.full.get('free_scarecrow'):
                from oot_rando.patching import free_scarecrow
                path = free_scarecrow.FLOW_PATH
                extra_raw[path], story['free_scarecrow'] = free_scarecrow.patch_flow(
                    extra_raw[path] if path in extra_raw else decompress(read(path), d))
            # A sign before the rainbow bridge tells its goal (and Ganon's Boss Key's): patching/bridge_sign.py.
            from oot_rando.patching import bridge_sign
            sign_map = raw_maps[bridge_sign.MAP] if bridge_sign.MAP in raw_maps else decompress(read(bridge_sign.MAP), d)
            raw_maps[bridge_sign.MAP], story['bridge_sign'] = bridge_sign.add_sign(
                sign_map, decompress(read(bridge_sign.TEMPLATE_MAP), d))
            sign_text = bridge_sign.sign_text(rando_options.drawn_bridge(full['options']),
                                              rando_options.ganon_key_requirement(full['options']))
            for path in sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m):
                extra_raw[path] = bridge_sign.add_message(extra_raw.get(path) or decompress(read(path), d), sign_text)
            story['bridge_sign']['text'] = sign_text
            # Dampé's race: a Song of Time block at the finish, a step up to the exit (patching/dampe_exit.py).
            from oot_rando.patching import dampe_exit
            grave_map = raw_maps[dampe_exit.MAP] if dampe_exit.MAP in raw_maps else decompress(read(dampe_exit.MAP), d)
            raw_maps[dampe_exit.MAP], story['dampe_exit'] = dampe_exit.add_block(
                grave_map, decompress(read(dampe_exit.TEMPLATE_MAP), d))
        elif start_values:
            check_start_values(extra_raw[GAMEDATA], start_values)
            extra_raw[opening] = add_start_values(extra_raw[opening], 'RandoCollected_Event3', start_values)
        skips = {'title_badge': title_badge}
        if opening_auto_skip:
            skips['link_house_open'] = True
        if settings.full is not None:
            skips['ocarina_guide'] = ocarina_guide
            skips['dc_boulder_bombs'] = dc_boulder
            skips['scrub_goods'] = scrub_goods
            if full.get('key_items'):
                skips['key_items'] = {'records': full['key_items'], 'hook': key_hook}
            if full.get('fake_traps'):
                skips['fake_traps'] = {'records': full['fake_traps'], 'hook': trap_hook}
            if full.get('item_effects'):
                skips['item_effects'] = full['item_effects']
            if full['progressive']['actors']:
                skips['progressive'] = {'converter': progressive_converter, 'hooks': full['progressive']['hooks']}
            skips['sword_chest'] = sword_chest
            skips['story_fixes'] = story
            if full.get('gift_get'):
                skips['gift_get'] = full['gift_get']
            if full.get('song_flows'):
                skips['songs'] = full['song_flows']
            if full.get('master_sword_flows'):
                skips['master_sword_flows'] = full['master_sword_flows']
            if forging_skips is not None:
                skips['forging'] = forging_skips
            if full.get('item_effects'):
                skips['item_effects'] = full['item_effects']
            poe_first, poe_count = rando_options.big_poe_counts(settings.full, settings_identity(settings))
            if (poe_count, poe_first) != (10, 5):
                skips['big_poes'] = [poe_count, poe_first]
            if settings.full.get('chicken_count', 7) != 7:
                skips['cuccos'] = settings.full['chicken_count']
        current_flow = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
        # Every seed: area presentations never play (patching/area_presentations.py):
        # pre-marked at the start in full mode, else left on their first frame.
        report('Area presentations skipped…')
        from oot_rando.patching.area_presentations import presentation_files
        presentation_auto_skip = bool(settings.auto_skip_cutscenes or (settings.full or {}).get('auto_skip_cutscenes'))
        flows, skips['area_presentations'] = presentation_files(
            current_flow, premarked=settings.full is not None, auto_skip=presentation_auto_skip)
        extra_raw.update(flows)
        if settings.full is not None:
            from oot_rando.patching.area_presentations import start_values as presentation_start_values
            skips['presentation_flags'] = presentation_start_values(presentation_auto_skip)
        if settings.in_game_toasts:
            report('Non-blocking HUD item toasts…')
            from oot_rando.patching.item_toasts import (
                FIRST_PICKUP_SUPPRESSED_FLAGS,
                actor_aliases_from_actor_info,
                apply_first_pickup_suppression,
                apply_item_toasts,
                apply_toast_mals,
            )
            shop_extra = [
                r['canonical']
                for r in (full or {}).get('repeatables', ())
                if r.get('kind') == 'shop'
            ]
            skips['item_toasts'] = apply_item_toasts(
                extra_raw,
                current_flow,
                extra_shop_actors=shop_extra,
                prepatched={'dm_sy_get_in_event': (full or {}).get('dm_sy_get_in_event_toast')},
            )
            toast_aliases = None
            if settings.full is not None:
                actor_info_path = RSDB_FILES['ActorInfo']
                toast_aliases = actor_aliases_from_actor_info(
                    extra_raw.get(actor_info_path) or decompress(read(actor_info_path), d),
                    extra_aliases={r['actor']: r['canonical'] for r in (full or {}).get('repeatables', ())},
                )
            skips['item_toasts']['mals'] = apply_toast_mals(
                extra_raw, members, current_flow, actor_aliases=toast_aliases
            )
            extra_raw[GAMEDATA] = apply_first_pickup_suppression(extra_raw[GAMEDATA])
            skips['item_toasts']['suppressed_first_pickups'] = dict(FIRST_PICKUP_SUPPRESSED_FLAGS)
        elif settings.skip_chest_cutscenes or (settings.full or {}).get('fast_chests'):
            report('Fast chest animations…')
            from oot_rando.patching.qol_patches import (
                CHEST_FLOW as _CHEST_FLOW,
                SMALL_CHEST_FLOW as _SMALL_CHEST_FLOW,
                quick_chest,
                quick_small_chest,
            )
            extra_raw[_CHEST_FLOW], skips['quick_chest'] = quick_chest(current_flow(_CHEST_FLOW))
            extra_raw[_SMALL_CHEST_FLOW], skips['quick_small_chest'] = quick_small_chest(
                current_flow(_SMALL_CHEST_FLOW)
            )
        auto_skip = bool(settings.auto_skip_cutscenes or (settings.full or {}).get('auto_skip_cutscenes'))
        if auto_skip:
            report('Auto-skipping cutscenes and story dialogues…')
            from oot_rando.patching.auto_skip_cutscenes import auto_skip_files
            all_flow_paths = [p for p in members if p.startswith('Event/EventFlow/') and p.endswith('.bfevfl.zs')]
            auto_flows, skips['auto_skip_cutscenes'] = auto_skip_files(
                current_flow, all_flow_paths, decompress(read(EVENT_SETTINGS), d))
            extra_raw.update(auto_flows)
        if settings.skip_locked_cutscenes:
            # Flow-driven cutscenes: native skip windows up to each
            # event, with idempotent state writes replayed when skipped. Analysed on
            # the original flows; flows already changed by another patch are left alone.
            report('Cutscenes skippable up to their events…')
            from oot_rando.patching.qol_patches import skip_window_candidates, cutscene_window_files
            flow_names = {p[len('Event/EventFlow/'):-len('.bfevfl.zs')] for p in members
                          if p.startswith('Event/EventFlow/') and p.endswith('.bfevfl.zs')}
            original_flow = lambda path: decompress(nup.read(members[path]), d)
            base_candidates = skip_window_candidates(decompress(read(EVENT_SETTINGS), d))
            candidates = []
            for n in base_candidates:
                if 'Event/EventFlow/' + n + '.bfevfl.zs' not in extra_raw:
                    candidates.append(n)
                if n + '.110' in flow_names and 'Event/EventFlow/' + n + '.110.bfevfl.zs' not in extra_raw:
                    candidates.append(n + '.110')
            flows, skips['cutscene_windows'] = cutscene_window_files(original_flow, flow_names, candidates)
            extra_raw.update(flows)
        if full is not None and full['souls'].get('languages'):
            from oot_rando.patching.npc_soul_adapter import language_flow_files
            tribes = set(full['souls']['languages'])
            report(f'Patching NPC talk flows for {len(tribes)} languages.')
            extra_raw.update(language_flow_files(
                current_flow, members, Byml(current_flow(EVENT_SETTINGS)).root, tribes))
        report('Analyzing event flow dependencies…')
        skips.update(complete_event_info(extra_raw, nup, members, d, read))
        # In place on the vanilla table (same size); chest rows are added after. The
        # area presentation rows always pause like the fountains (their skip windows).
        report('Dialogues and area presentations skippable with + …')
        extra_raw[EVENT_SETTINGS], skips['dialogues'] = patch_dialogues(
            decompress(read(EVENT_SETTINGS), d),
            settings.skip_auto_dialogues,
            True,
            tuple(skips.get('cutscene_windows', ())),
        )
        if settings.in_game_toasts:
            from oot_rando.patching.item_toasts import patch_big_chest_event_setting
            extra_raw[EVENT_SETTINGS] = patch_big_chest_event_setting(extra_raw[EVENT_SETTINGS])
            skips['item_toasts']['big_chest_event_setting'] = True
        plain_raw = {}
        mailbox_items = ap_records(settings)
        if mailbox_items:
            # Items of other worlds: the client sets a Bool in the game's memory, the
            # global sequence starts an item-get event (patching.ap_mailbox). After the
            # sub-flow completion above: its own row lists what it calls.
            report('Archipelago item reception…')
            from oot_rando.patching import ap_mailbox
            from oot_rando.patching.event_info import GAME_ANALYZED_EVENT_INFO, flow_path as mailbox_flow_path
            current_raw = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
            extra_raw[ap_mailbox.FLOW_PATH] = ap_mailbox.add_entries(
                current_raw(ap_mailbox.FLOW_PATH),
                mailbox_items,
                toasts=False,
            )
            mailbox_flows = lambda name: (extra_raw[ap_mailbox.FLOW_PATH] if name == ap_mailbox.FLOW
                                          else current_raw(mailbox_flow_path(name))
                                          if mailbox_flow_path(name) in members else None)
            extra_raw[EVENT_SETTINGS] = ap_mailbox.add_event_rows(current_raw(EVENT_SETTINGS), mailbox_items)
            extra_raw[GAME_ANALYZED_EVENT_INFO], mailbox_row = ap_mailbox.add_analyzed_rows(
                current_raw(GAME_ANALYZED_EVENT_INFO), mailbox_items, mailbox_flows)
            plain_raw[ap_mailbox.MAIN_UPDATE] = ap_mailbox.patch_main_update(read(ap_mailbox.MAIN_UPDATE),
                                                                             mailbox_items)
            extra_raw[GAMEDATA] = add_saved_flags(extra_raw[GAMEDATA], {
                ap_mailbox.SIGNAL: False,
                **{flag: False for record in mailbox_items for flag in (record['recv'], record['got'])}})
            skips['ap_mailbox'] = {
                'items': mailbox_items,
                'row': mailbox_row,
                'signal': ap_mailbox.SIGNAL,
                'toasts': False,
            }
        if full is not None and full['progressive']['actors']:
            # Safety net of the progressive tokens: the global sequence converts any token
            # got by a route that reaches no converter call (patching.progressive).
            from oot_rando.patching import progressive
            from oot_rando.patching.event_info import GAME_ANALYZED_EVENT_INFO as info_path, flow_path as watch_flow_path
            watch_raw = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
            watch_flows = lambda name: (watch_raw(watch_flow_path(name)) if watch_flow_path(name) in members else None)
            extra_raw[EVENT_SETTINGS] = progressive.watch_event_row(watch_raw(EVENT_SETTINGS))
            extra_raw[info_path], watch_row = progressive.watch_analyzed_row(watch_raw(info_path), watch_flows)
            main_update = plain_raw.get(progressive.MAIN_UPDATE) or read(progressive.MAIN_UPDATE)
            plain_raw[progressive.MAIN_UPDATE] = progressive.patch_main_update(main_update, full['progressive']['actors'])
            skips['progressive_watch'] = {'tokens': list(full['progressive']['actors']), 'row': watch_row}
        if full is not None:
            from oot_rando.patching import bow_gated_arrows
            from oot_rando.patching.event_info import GAME_ANALYZED_EVENT_INFO as bg_info_path, flow_path as bg_flow_path
            bg_raw = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
            bg_flows = lambda name: (bg_raw(bg_flow_path(name)) if bg_flow_path(name) in members else None)
            extra_raw[EVENT_SETTINGS] = bow_gated_arrows.watch_bow_gate_event_row(bg_raw(EVENT_SETTINGS))
            extra_raw[bg_info_path], bg_watch_row = bow_gated_arrows.watch_bow_gate_analyzed_row(
                bg_raw(bg_info_path), bg_flows)
            bg_main = plain_raw.get(bow_gated_arrows.MAIN_UPDATE) or read(bow_gated_arrows.MAIN_UPDATE)
            plain_raw[bow_gated_arrows.MAIN_UPDATE] = bow_gated_arrows.patch_main_update_bow_gate(bg_main)
            skips['bow_gated_arrows'] = {'gate': bow_gate_report, 'row': bg_watch_row}
        ganon_goal = rando_options.ganon_key_requirement(full['options']) if full is not None else None
        if ganon_goal:
            # Ganon's Boss Key on a counted goal: the global sequence hands it over once the goal
            # is reached (patching/ganon_key.py), with the reception's item get.
            report("Ganon's Boss Key given at its goal…")
            from oot_rando.patching import ap_mailbox, ganon_key
            from oot_rando.patching.event_info import GAME_ANALYZED_EVENT_INFO as key_info, flow_path as key_flow_path
            key_raw = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
            key_record = ganon_key.record()
            extra_raw[ap_mailbox.FLOW_PATH] = ap_mailbox.add_entries(
                key_raw(ap_mailbox.FLOW_PATH), [key_record], dispatch=False, toasts=False)
            key_flows = lambda name: (extra_raw[ap_mailbox.FLOW_PATH] if name == ap_mailbox.FLOW
                                      else key_raw(key_flow_path(name)) if key_flow_path(name) in members else None)
            extra_raw[EVENT_SETTINGS] = ap_mailbox.add_event_rows(key_raw(EVENT_SETTINGS), [key_record], dispatch=False)
            extra_raw[key_info], key_row = ap_mailbox.add_analyzed_rows(
                key_raw(key_info), [key_record], key_flows, dispatch=False)
            main_update = plain_raw.get(ganon_key.MAIN_UPDATE) or read(ganon_key.MAIN_UPDATE)
            plain_raw[ganon_key.MAIN_UPDATE] = ganon_key.patch_main_update(main_update, read(ganon_key.QUERY_MODULE))
            extra_raw[GAMEDATA] = ganon_key.add_expressions(extra_raw[GAMEDATA], *ganon_goal)
            skips['ganon_key'] = {'mode': ganon_goal[0], 'count': ganon_goal[1], 'row': key_row}
        trade_items = rando_options.adult_trade_items(full['options']) if full is not None else []
        if trade_items:
            # Adult trade start items (patching/trade_quest.py): getting one moves the trade quest
            # to the step its giver leaves it at; a found timed item never spoils.
            report('Adult trade quest start items…')
            from oot_rando.patching import ap_mailbox, trade_quest
            from oot_rando.patching.event_info import GAME_ANALYZED_EVENT_INFO as trade_info, flow_path as trade_flow_path
            trade_raw = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
            trade_records = [trade_quest.record(item) for item in trade_items]
            extra_raw[ap_mailbox.FLOW_PATH] = ap_mailbox.add_entries(
                trade_raw(ap_mailbox.FLOW_PATH), trade_records, dispatch=False,
                donor=trade_raw(trade_flow_path(trade_quest.DONOR_FLOW)), toasts=False)
            trade_flows = lambda name: (extra_raw[ap_mailbox.FLOW_PATH] if name == ap_mailbox.FLOW
                                        else trade_raw(trade_flow_path(name)) if trade_flow_path(name) in members else None)
            extra_raw[EVENT_SETTINGS] = ap_mailbox.add_event_rows(trade_raw(EVENT_SETTINGS), trade_records, dispatch=False)
            extra_raw[trade_info], trade_row = ap_mailbox.add_analyzed_rows(
                trade_raw(trade_info), trade_records, trade_flows, dispatch=False)
            main_update = plain_raw.get(trade_quest.MAIN_UPDATE) or read(trade_quest.MAIN_UPDATE)
            plain_raw[trade_quest.MAIN_UPDATE] = trade_quest.patch_main_update(
                main_update, read(trade_quest.QUERY_MODULE), trade_items)
            extra_raw[GAMEDATA] = trade_quest.add_expressions(extra_raw[GAMEDATA], trade_items)
            skips['trade_quest'] = {'items': list(trade_items), 'row': trade_row}
        if full is not None and full['options'].get('adult_trade') == 'shuffle':
            # Adult Trading "Shuffled": no timer, and Anju trades whenever the cucco is in the pouch.
            report('Adult trade quest in any order…')
            from oot_rando.patching import trade_quest
            extra_raw[trade_quest.ANJU_FLOW] = trade_quest.anju_any_order(
                extra_raw.get(trade_quest.ANJU_FLOW) or decompress(read(trade_quest.ANJU_FLOW), d))[0]
            extra_raw[GAMEDATA] = trade_quest.timer_off(extra_raw[GAMEDATA])
            skips['trade_shuffle'] = True
        from oot_rando.patching import ganon_trials
        if full is not None and list(full['required_trials']) != list(ganon_trials.TRIALS):
            skips['ganon_trials'] = {'required': list(full['required_trials'])}
        if full is not None and settings.full.get('medallion_locked_trials'):
            # Medallion locked trials: each trial door runs its own row, which opens the
            # door only with the trial's medallion (patching/ganon_trials.py). After the
            # sub-flow completion, like the chest rows below.
            report('Trial doors locked by their medallion…')
            current_raw = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
            door_map = raw_maps[ganon_trials.MAP] if ganon_trials.MAP in raw_maps else decompress(read(ganon_trials.MAP), d)
            settings_raw = current_raw(EVENT_SETTINGS)
            door_rows = {row['__RowId']: row for row in Byml(settings_raw).root}
            door_records = ganon_trials.door_records(Byml(door_map).root, door_rows)
            raw_maps[ganon_trials.MAP] = patch_strings(door_map, ganon_trials.map_edits(door_records))
            for path, flow_records in sorted(ganon_trials.by_flow(door_records).items()):
                extra_raw[path] = ganon_trials.add_entries(current_raw(path), flow_records)
            from oot_rando.patching import chest_flags as row_copies
            extra_raw[EVENT_SETTINGS] = row_copies.add_rows(settings_raw, door_records)
            extra_raw[row_copies.ANALYZED], door_analyzed = row_copies.add_analyzed_rows(
                current_raw(row_copies.ANALYZED), door_records)
            skips['ganon_trials'] = dict(skips.get('ganon_trials', {}), doors=door_records, analyzed_rows=door_analyzed)
        if full is not None:
            # Chests save no flag of their own: each chest, shuffled or left in place, runs
            # its own copy of its opening event, which sets a saved Bool first (tracking,
            # Archipelago). Last of the event patches: the copied rows inherit every
            # completed list.
            report('Opening flags of the chests…')
            from oot_rando.patching import chest_flags
            current_raw = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
            map_root = lambda path: Byml(raw_maps[path] if path in raw_maps else decompress(read(path), d)).root
            settings_raw = current_raw(chest_flags.EVENT_SETTINGS)
            settings_rows = {row['__RowId']: row for row in Byml(settings_raw).root}
            # Not ``chests``: that name holds the Kokiri chests the spoiler lists below.
            flagged = full['placements'] + chest_flags.vanilla_placements(full['matches'], full['placements'])
            records, skipped = chest_flags.plan_records(flagged, map_root, settings_identity(settings), settings_rows)
            for resource, edits in sorted(chest_flags.map_edits(records).items()):
                raw_maps[resource] = patch_strings(raw_maps[resource] if resource in raw_maps
                                                   else decompress(read(resource), d), edits)
            for path, flow_records in sorted(chest_flags.by_flow(records).items()):
                extra_raw[path] = chest_flags.add_entries(current_raw(path), flow_records)
            extra_raw[chest_flags.EVENT_SETTINGS] = chest_flags.add_rows(settings_raw, records)
            extra_raw[chest_flags.ANALYZED], analyzed = chest_flags.add_analyzed_rows(
                current_raw(chest_flags.ANALYZED), records)
            extra_raw[GAMEDATA] = add_saved_flags(extra_raw[GAMEDATA], {r['flag']: False for r in records})
            for record in records:
                full['matches'][record['id']]['tracking_flag'] = record['flag']
            skips['chest_flags'] = {'records': records, 'skipped': skipped, 'analyzed_rows': analyzed}
            if full.get('cows'):
                from oot_rando.patching import cow_adapter
                from oot_rando.patching.event_info import flow_path as cow_flow_path
                cow_records = full['cows']
                for path, flow_records in sorted(cow_adapter.by_flow(cow_records).items()):
                    extra_raw[path] = cow_adapter.add_entries(current_raw(path), flow_records)
                cow_flows = lambda name: (current_raw(cow_flow_path(name)) if cow_flow_path(name) in members else None)
                extra_raw[chest_flags.EVENT_SETTINGS] = chest_flags.add_rows(
                    current_raw(chest_flags.EVENT_SETTINGS), cow_records)
                extra_raw[chest_flags.ANALYZED], _ = cow_adapter.add_analyzed_rows(
                    current_raw(chest_flags.ANALYZED), cow_records, cow_flows)
                extra_raw[GAMEDATA] = add_saved_flags(
                    extra_raw[GAMEDATA], {r['flag']: False for r in cow_records})
                skips['cows'] = cow_records
            from oot_rando.patching import gossip_hints
            if gossip_hints.enabled(settings.full):
                report('Dynamic Gossip Stone stall hints…')
                hint_cfg = gossip_hints.config_from_options(settings.full)
                hint_flags_by_id = {
                    gid: entry['tracking_flag']
                    for gid, entry in full['matches'].items()
                    if entry.get('tracking_flag')
                }
                hint_steps = gossip_hints.plan_hint_steps(
                    full['spoiler'],
                    full['checks'],
                    full['playthrough'],
                    hint_flags_by_id,
                    full['progressive']['tokens'],
                    full['required_trials'],
                    settings.full,
                    settings.open_forest,
                )
                extra_raw[GAMEDATA] = gossip_hints.register_gamedata(extra_raw[GAMEDATA], hint_steps)
                gossip_raw = current_raw(gossip_hints.GOSSIP_FLOW_PATH)
                extra_raw[gossip_hints.GOSSIP_FLOW_PATH] = gossip_hints.patch_gossip_flow(
                    gossip_raw, hint_steps, settings.full
                )
                hint_main = plain_raw.get(gossip_hints.MAIN_UPDATE) or read(gossip_hints.MAIN_UPDATE)
                plain_raw[gossip_hints.MAIN_UPDATE] = gossip_hints.patch_main_update_stall_timer(
                    hint_main, hint_steps
                )
                mals_archives = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)
                for mpath in mals_archives:
                    lang = mpath.split('/', 1)[1].split('.', 1)[0]
                    extra_raw[mpath] = gossip_hints.patch_mals_archive(
                        current_raw(mpath), lang, hint_steps, hint_cfg
                    )
                skips['gossip_hints'] = {
                    'mode': hint_cfg['mode'],
                    'max_stage': hint_cfg['max_stage'],
                    'minutes': hint_cfg['minutes'],
                    'followup': hint_cfg['followup'],
                    'mask': hint_cfg['mask'],
                    'steps': len(hint_steps),
                }
            # Meeting Zelda before the Deku Tree must not send Mido away from his wall.
            from oot_rando.patching.qol_patches import MIDO_SCHEDULE, keep_mido_at_post
            plain_raw[MIDO_SCHEDULE], skips['mido_post'] = keep_mido_at_post(read(MIDO_SCHEDULE))
            # Quick gear & trade-item switching: D-pad up (masks/Lens), down (boots), right (trade items).
            from oot_rando.patching import gear_cycle
            plain_raw[gear_cycle.COUNTER_MODULE] = gear_cycle.patch_counter(read(gear_cycle.COUNTER_MODULE))
            for mpath in sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m):
                lang = mpath.split('/', 1)[1].split('.', 1)[0]
                extra_raw[mpath] = gear_cycle.patch_mals_archive(
                    extra_raw.get(mpath) or decompress(read(mpath), d), lang
                )
            skips['gear_cycle'] = True
        # Apply last: derived world/shop/drop actors can embed the same pouch data.
        from oot_rando.patching import bomb_refills
        skips['bomb_refills'] = bomb_refills.apply(
            extra_raw, new_files, lambda path: decompress(read(path), d))
        from oot_rando.patching import elemental_arrows
        for path, fix in elemental_arrows.resource_fixes():
            target = extra_raw if path.endswith('.zs') else plain_raw
            raw = target.get(path)
            if raw is None:
                raw = decompress(read(path), d) if path.endswith('.zs') else read(path)
            target[path] = fix(raw)
        skips['elemental_arrows'] = True
        from oot_rando.patching import trade_slots
        for path, fix in trade_slots.resource_fixes():
            raw = plain_raw.get(path)
            if raw is None:
                raw = read(path)
            plain_raw[path] = fix(raw)
        skips['trade_slots'] = True
        if (settings.full or {}).get('blue_fire_arrows', False):
            from oot_rando.patching import blue_fire_arrows
            for path, fix in blue_fire_arrows.resource_fixes():
                extra_raw[path] = fix(extra_raw.get(path) or decompress(read(path), d))
            skips['blue_fire_arrows'] = True
        if (settings.full or {}).get('multi_piece_forging'):
            from oot_rando.patching import golden_scale_speed
            adult_bunny_hood = bool(settings.full.get('forging_core_items', True))
            skips['golden_scale_speed'] = golden_scale_speed.apply(
                extra_raw,
                lambda path: decompress(read(path), d),
                adult_bunny_hood=adult_bunny_hood,
            )
        replacement_stats = None
        if rules:
            replacement_stats = item_replacements.apply_to_generation(
                nup, members, raw_maps, extra_raw, plain_raw, new_files, d, read, report,
                economy_preset=settings.economy_preset,
                custom_rupee_replacements=settings.custom_rupee_replacements, raw_cache=raw_cache,
                seed=settings.seed, owned=full['economy_owned'])
            raw_cache.clear()
            skips['item_replacements'] = replacement_stats
        from oot_rando.patching import magic_capacity
        skips['magic_capacity'] = magic_capacity.apply(
            extra_raw, new_files, lambda path: decompress(read(path), d))
        from oot_rando.patching import ammo_refills
        skips['ammo_refills'] = ammo_refills.apply(
            extra_raw, new_files, lambda path: decompress(read(path), d))
        report('Compressing and checking generated resources…')
        growths = {}
        for path, raw in sorted(raw_maps.items()):
            source = read(path)
            growth = len(raw) - len(decompress(source, d))
            if growth < 0:
                raise ValueError('A composed map shrank unexpectedly.')
            growths[path] = growth
            compress(path, raw, source)
        compress_changed(extra_raw, files, growths, read, d)
        for path, raw in sorted(plain_raw.items()):
            # Uncompressed resources (sequence AI): written as they are.
            growths[path] = max(len(raw) - len(read(path)), 0)
            files[path] = raw
        new_sizes = {}
        rest_raw = decompress(read(RESTBL), d)
        for path, (raw, template) in sorted(new_files.items()):
            compress(path, raw, read(template))
            # A copy of a resource (model, texture) needs at least the original's allocation,
            # plus gsys::ModelResource runtime heap headroom for custom BFRES models.
            headroom = max(0x40000, len(raw) // 8) if path.startswith('Model/') else 0x1000
            new_sizes[path] = max((len(raw) + headroom + 4095) & ~4095, allocation(rest_raw, template) or 0)
        allocations = grow_resource_table(files, growths, new_sizes, read, d)
        if settings.skip_locked_cutscenes or auto_skip:
            report('Skippable cutscenes…')
            cutscenes, skips['cutscenes'] = cutscene_files(read)
            files.update(cutscenes)

        from oot_rando import __version__ as app_version
        manifest = {'schema_version': 1, 'generator_version': GENERATOR_VERSION,
                    'adapter_version': ADAPTER_VERSION, 'app_version': app_version,
                    'patch_revision': PATCH_REVISION, 'seed_id': settings_identity(settings),
                    'title_id': TITLE, 'build_id': BUILD, 'settings': settings.to_dict(),
                    'scope': 'Four Kokiri chests, ordinary chests, explicit drops of the selected pots, bushes and rocks, and QoL. Progression and ambiguous sources kept.',
                    'files': {p: {'size': len(v), 'sha256': sha256(v)} for p, v in sorted(files.items())},
                    # Sorted: the read order follows set iterations (not stable across processes).
                    'source_files': dict(sorted(sources.items())), 'resource_allocations': allocations,
                    'coverage': world['coverage'], 'skips': skips, 'progression_randomized': full is not None,
                    'complete_randomizer': False,
                    'validation': 'Static checks done; this composed seed is still to be tested in game.'}
        if settings.full is not None:
            manifest['kokiri_shop_flag'] = KOKIRI_SHORT_STOCK_HIDDEN   # older seeds: the seed marker
        if save_seed_id:
            manifest['save_seed_id'] = save_seed_id
        if saves_from:
            manifest['saves_from'] = str(saves_from)
        if start_values:
            # Values a game started before a fix never received (randomizer/save_patch.py).
            manifest['start_values'] = dict(sorted(start_values.items()))
        if full is not None:
            families = sorted({p['source'] for p in full['placements']})
            manifest['scope'] = ('Full glitchless randomizer: sources shuffled together ('
                                 + ', '.join(families) + ') placed by the remake glitchless solver and checked by a '
                                 'second playthrough; other sources unchanged.')
            manifest['full_randomizer'] = {
                'logic_world_version': full['logic_world_version'],
                'logic_world_sha256': full['logic_world_sha256'], 'coverage': full['coverage'], 'attempts': full['attempts'],
                'experimental': rando_options.experimental_choices(settings.full),
                'souls': full['souls']['items'], 'new_save_required': bool(full['souls']['items']),
                'derived_actors': full['derived_actors'],
                'sources': dict(sorted(__import__('collections').Counter(
                    p['source'] for p in full['placements']).items()))}
            if full.get('archipelago'):
                # Read by the Archipelago client: location IDs and items found in other worlds.
                manifest['archipelago'] = full['archipelago']
            elif full.get('starting'):
                manifest['starting'] = full['starting']
        checks = {'schema_version': 1, 'seed_id': manifest['seed_id'],
                  # With the complete randomizer its catalogue lists every check (the
                  # four historical Kokiri chests included): no duplicates.
                  'checks': full['checks'] + world['checks'] if full else (
                      [dict(check, randomized=active and check['id'] not in settings.excluded_checks)
                       for check in CHECKS] + world['checks'])}
        if full is not None:
            # The tracker's map view: where each check stands, from the player's own maps.
            from oot_rando.game import map_places
            placed = map_places.attach(checks['checks'], full['matches'],
                                       map_places.cached(lambda path: Byml(decompress(read(path), d)).root))
            report(f'Map places of {placed} checks recorded for the tracker.')
            # Gold Skulltulas left in place: their rows get the game's position where it can
            # only be theirs; the other positions are kept for the pin editor to name.
            checks['map_spots'] = map_places.attach_spots(checks['checks'], full.get('skulltula_spots') or [])
            for row in checks['checks']:                 # NPC gifts and other event rewards
                if not row.get('places') and row['id'] in (full.get('event_places') or {}):
                    row['places'] = full['event_places'][row['id']]
        spoiler = {'schema_version': 1, 'seed_id': manifest['seed_id'],
                   'placements': [dict(c, id=c['hash'], category='kokiri_chests', resources=[MAP, ADULT_MAP])
                                  for c in chests] + world['placements']
                                  + ([dict(p, category='full_' + ('chests' if p['source'] == 'chest' else p['source']))
                                      for p in full['spoiler']] if full else []),
                   'playthrough': full['playthrough'] if full else []}
        if replacement_stats and replacement_stats['greg_exception']:
            spoiler['greg_exception'] = list(replacement_stats['greg_exception'])

        def tracking_read(path):
            if path in extra_raw:
                return extra_raw[path]
            if path in new_files:
                return new_files[path][0]
            return decompress(read(path), d)

        tracking = build_tracking(manifest['seed_id'], checks['checks'], full, tracking_read)
        tracking['seed_marker'] = str(murmur3(marker_name))
        tracking['event_markers'][opening] = seed_markers
        if goal_name:
            tracking['goal_marker'] = str(murmur3(goal_name))
            tracking['event_markers'][GOAL_FLOW] = goal_markers
        if full is None:
            from oot_rando.game.remake_world import actor_item
            for c in chests:
                row = tracking['checks'].get(str(c['hash']))
                if row:
                    row['reward'] = reward_label(actor_item(c['after'], 'KokiriForest'), c['after'])
            for placement in world['placements']:
                row = tracking['checks'].get(placement['id'])
                if row:
                    actor = placement.get('after', '')
                    row['reward'] = reward_label(actor_item(actor, placement.get('folder', '')), actor)
        if replacement_stats:
            item_replacements.relabel_tracker(tracking, full, replacement_stats)
        tracking_bytes = json.dumps(tracking, ensure_ascii=False, indent=2).encode('utf-8')
        manifest['tracking'] = {'schema_version': 1, 'sha256': sha256(tracking_bytes),
                                'new_save_required': True, 'mode': 'save'}
        report('Writing the mod and its manifests atomically…')
        def write_spoiler_text(staging):
            # Human-readable spoiler and Longshot 4.0.0 mod.toml next to spoiler.json (not part of manifest['files']).
            from oot_rando.longshot_v4 import make_mod_id, write_mod_toml
            from oot_rando.randomizer.spoiler_report import SPOILER_TEXT, load_report, write_text
            write_text(load_report(staging), staging / SPOILER_TEXT)
            is_impshot_seed_out = output.name.lower() == 'impshot_seed' or (
                output.name.lower() == 'seed'
                and output.parent.name.lower().startswith(('.seed-stage-', 'impshot'))
            )
            seed_mod_id = (
                'impshot/seed'
                if is_impshot_seed_out
                else make_mod_id(output.name, owner='local')
            )
            write_mod_toml(
                staging,
                mod_id=seed_mod_id,
                name=f"OoT Randomizer ({manifest['seed_id'][:8]})",
                version='1.0.0',
                order='last',
                description='Generated Ocarina of Time Remake Randomizer seed.',
            )
        publish_mod(output, files, {'manifest.json': json_document(manifest), 'checks.json': json_document(checks),
                                    'spoiler.json': json_document(spoiler), 'tracking.json': tracking_bytes},
                    write_spoiler_text)
        report('Generation done.')
        return manifest
    finally:
        nup.stream.close()


def _build_full(nup, dictionaries_, members, settings, raw_maps, sources, read, report, raw_cache=None):
    """Plan and compose the complete randomizer. Returns (plan, modified, new)."""
    from collections import defaultdict
    from oot_rando.randomizer import full_randomizer

    report('Reading the remake logic…')
    data = World()
    maps, groups, enemies, extra = scan_world(nup, dictionaries_, members, report, raw_cache=raw_cache)
    npcs = scan_seed_npcs(maps, settings.full, raw_maps, read, dictionaries_)
    if settings.archipelago is not None:
        from oot_rando.archipelago import bridge
        patch = settings.archipelago
        needs_npcs = settings.full.get('shuffle_npc_souls', 'off') != 'off'
        scan = bridge.scan_fingerprint(groups, enemies, extra, npcs if needs_npcs else None)
        if needs_npcs and patch['scan'] == bridge.scan_fingerprint(groups, enemies, extra):
            raise ValueError('This Archipelago patch predates the native NPC soul catalog: '
                             'rebuild the apworld and generate again.')
        if patch['game_build'] != BUILD or patch['world'] != data.fingerprint() or patch['scan'] != scan:
            raise ValueError('This Archipelago patch was generated with an apworld built from another game '
                             'or another version of the application: rebuild the apworld and generate again.')
        report('Applying the Archipelago placements…')
        plan = full_randomizer.plan_assigned(data, settings.full, groups, enemies, patch['seed_key'],
                                             bridge.assigned_items(patch), settings.open_forest, report,
                                             extra=extra, labels=bridge.foreign_labels(patch),
                                             starting=patch.get('precollected', ()), npcs=npcs)
        plan['archipelago'] = {'starting': plan['starting'], 'seed_name': patch.get('seed_name'), 'slot_name': patch.get('slot_name'),
                               'player': patch.get('player'), 'location_ids': patch.get('location_ids', {}),
                               'remote': patch['remote'], 'spheres': bridge.patch_spheres(patch)}
    else:
        report('Glitchless placement and independent check…')
        from oot_rando.patching import item_replacements
        rules = item_replacements.economy_replacements(settings.economy_preset, settings.custom_rupee_replacements)
        cycle = item_replacements.ReplacementCycle(rules) if rules else None
        plan = full_randomizer.plan(data, settings.full, groups, enemies, settings_identity(settings),
                                    settings.open_forest, report, extra=extra,
                                    substitute=cycle.next_target if cycle else None, npcs=npcs)
        if rules:
            plan['economy_owned'] = item_replacements.owned_sources(plan, maps)
    from oot_rando.game import map_places
    plan['skulltula_spots'] = map_places.skulltula_spots(extra, data, skip=set(plan['matches']))
    plan['event_places'] = map_places.event_places(plan['matches'], maps)     # NPC gifts: where the NPC stands
    from oot_rando.patching.repeatable_adapter import (prepare_repeatables, patch_repeatable_sources,
                                     build_repeatable_packs, register_repeatable_flags)
    repeatables = prepare_repeatables(
        plan, maps, keep_when_full=rando_options.stored_value(settings.full, 'keep_minor_when_full'))
    repeatable_actors = {r['actor'] for r in repeatables}
    plan['repeatables'] = repeatables
    for record in repeatables:
        plan['matches'][record['id']]['tracking_flag'] = record['flag']
        if record.get('seen_flag'):   # a rupee or heart kept for later (full pouch) has dropped
            plan['matches'][record['id']]['seen_flag'] = record['seen_flag']
        for row in plan['spoiler']:
            if row['id'] == record['id']:
                row['reward_actor'] = row['actor']
                row['actor'] = record['actor']
    changes, event_changes, lifts = defaultdict(list), defaultdict(list), defaultdict(dict)
    # Unshuffled sources of a fixed progressive level give a token too (full_randomizer.native_sources).
    natives = plan['progressive']['natives']
    for placement in plan['placements'] + natives:
        unchanged = placement['after'] == placement['before']
        for patch in placement['patches']:
            if 'after' in patch:      # own value (scrub price or Tier 3 Drop__DropTable clear)
                if 'event' in patch:
                    event_changes[patch['resource']].append(
                        (patch['event'], patch['param'], patch['before'], patch['after']))
                elif not unchanged:
                    changes[patch['resource']].append({'path': tuple(patch['path']), 'before': patch['before'],
                                                       'after': patch['after']})
            elif unchanged and (list(patch.get('path', ()))[-1:] != ['Drop__DropActor_Substitute']
                                or patch.get('before') == placement['after']):
                continue
            elif 'event' in patch:
                event_changes[patch['resource']].append(
                    (patch['event'], patch['param'], patch['before'], placement['after']))
            else:
                changes[patch['resource']].append({'path': tuple(patch['path']), 'before': patch['before'],
                                                   'after': placement['after']})
                if patch['path'][-1] == 'Gyaml':
                    logical_after = placement.get('reward_actor', placement['after'])
                    height = ground_lift(patch['before'], logical_after)
                    if height:
                        lifts[patch['resource']][patch['path'][1]] = height
                    scale = world_scale(logical_after)
                    if scale != 1.0:
                        if 'Scale' in maps[patch['resource']]['root']['Actors'][patch['path'][1]]:
                            raise ValueError('Freestanding spot already scaled: ' + patch['resource'])
                        changes[patch['resource']].append({'path': tuple(patch['path'][:-1]) + ('Scale',),
                                                           'before': None, 'after': (scale,) * 3})
    for resource, edits in presence_changes(plan['souls']['edits'] + plan['souls'].get('door_edits', []),
                                            {path: maps[path]['root'] for path in maps}).items():
        changes[resource].extend(edits)
    from oot_rando.catalog.filler_drops import NOTHING_ACTOR
    actors = {p['after'] for p in plan['placements'] + natives} - {p['before'] for p in plan['placements']}
    for actor in sorted(actors):
        if (actor.startswith(('Item_Soul_', 'Item_AP_', 'Item_Trap_', 'Item_Part_')) or actor == NOTHING_ACTOR
                or is_derived(actor) or actor in repeatable_actors
                or _is_key_actor(actor) or is_token(actor)
                or (settings.full.get('shuffle_master_sword') and actor == MASTER_SWORD_ACTOR)):
            continue
        if 'Pack/Actor/' + actor + '.pack.zs' not in members:
            raise ValueError('Reward actor missing from the game: ' + actor)
    for resource, edits in sorted(changes.items()):
        report('Composition : ' + resource.split('/')[-1])
        if resource not in raw_maps:
            sources[resource] = sha256(maps[resource]['compressed'])
        raw_maps[resource] = lift_actors(patch_strings(raw_maps.get(resource, maps[resource]['raw']), edits),
                                         lifts.get(resource, {}))
    patch_repeatable_sources(repeatables, maps, raw_maps)
    modified, new = {}, {}
    if settings.full.get('shuffle_master_sword'):
        from oot_rando.patching.master_sword_item import build_files as build_master_sword_files
        master_modified, master_new = build_master_sword_files(
            lambda path: decompress(read(path), dictionaries_))
        modified.update(master_modified)
        new.update(master_new)
    if plan['souls']['items']:
        report('Building souls: items, tables, flags and texts…')
        messages = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)
        if not messages:
            raise ValueError('Message archives not found: soul names cannot be shown.')
        # Read the tables already modified (Master Sword rows), keep the files built before.
        soul_modified, soul_new = build_soul_files(
            lambda path: modified[path] if path in modified else decompress(read(path), dictionaries_),
            plan['souls']['items'], messages)
        modified.update(soul_modified)
        new.update(soul_new)
        from oot_rando.patching import soul_models
        smod_modified, smod_packs, smod_resources = soul_models.build_files(
            lambda path: modified[path] if path in modified else decompress(read(path), dictionaries_),
            lambda actor: new[f'Pack/Actor/{actor}.pack.zs'][0],
            plan['souls']['items'])
        modified.update(smod_modified)
        for pack_path, raw_sarc in smod_packs.items():
            new[pack_path] = (raw_sarc, new[pack_path][1])
        new.update(smod_resources)
        # Enemies with their own Presence read "soul AND vanilla condition" BoolExps.
        from oot_rando.patching.soul_adapter import GAMEDATA as _GAMEDATA, add_soul_expressions
        modified[_GAMEDATA] = add_soul_expressions(
            modified.get(_GAMEDATA) or decompress(read(_GAMEDATA), dictionaries_), plan['souls']['edits'])
        if plan['souls'].get('languages'):
            from oot_rando.patching.npc_soul_adapter import patch_language_messages
            lang_tribes = tuple(plan['souls']['languages'])
            for m_path in messages:
                lang_code = m_path.split('/', 1)[1].split('.', 1)[0]
                modified[m_path] = patch_language_messages(
                    modified.get(m_path) or decompress(read(m_path), dictionaries_),
                    lang_code,
                    lang_tribes,
                )
    # Dungeon-specific keys (key rings, boss keys found outside their dungeon).
    from oot_rando.patching.key_adapter import (build_key_files, check_dungeon_data, check_got_flags, is_key_actor,
                                               key_records)
    def _reward(placement):   # repeatable pickups keep their reward actor apart
        actor = placement.get('reward_actor', placement['after'])
        return canonical_of(actor) if is_derived(actor) else actor

    key_items = {p['item'] for p in plan['placements'] if is_key_actor(_reward(p))}
    # Received from other worlds too: the mailbox hands over the same actors.
    key_items = sorted(key_items | set(_mailbox_key_items(ap_records(settings))))
    if rando_options.ganon_key_requirement(plan['options']):
        # Ganon's Boss Key on a goal: handed over by the seed's own key actor (patching/ganon_key.py).
        from oot_rando.patching.ganon_key import KEY_ITEM as _GANON_KEY
        key_items = sorted(set(key_items) | {_GANON_KEY})
    plan['key_items'] = key_records(key_items)
    if plan['key_items']:
        report("Building dungeon-specific items (key rings, boss keys, maps, compasses)…")
        messages = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)

        def key_read(path):
            return modified[path] if path in modified else decompress(read(path), dictionaries_)

        from oot_rando.patching.soul_adapter import GAMEDATA as _GAMEDATA
        check_dungeon_data(key_read(_GAMEDATA), plan['key_items'])
        key_modified, key_new = build_key_files(key_read, plan['key_items'], messages)
        check_got_flags(key_modified[_GAMEDATA], plan['key_items'])
        modified.update(key_modified)
        new.update(key_new)
        from oot_rando.patching import key_models
        kmod_modified, kmod_packs, kmod_resources = key_models.build_files(
            key_read, lambda actor: new[f'Pack/Actor/{actor}.pack.zs'][0],
            [r['actor'] for r in plan['key_items']])
        modified.update(kmod_modified)
        for pack_path, raw_sarc in kmod_packs.items():
            new[pack_path] = (raw_sarc, new[pack_path][1])
        new.update(kmod_resources)
    if settings.archipelago is not None:
        from oot_rando.archipelago.bridge import foreign_items
        from oot_rando.patching.ap_item import build_ap_files
        placed = {p['item'] for p in plan['placements']}
        ap_items = {item: label for item, label in foreign_items(settings.archipelago).items() if item in placed}
        if ap_items:
            report(f'Building {len(ap_items)} Archipelago items (medallion with the logo, names)…')
            messages = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)

            def ap_read(path):
                return modified[path] if path in modified else decompress(read(path), dictionaries_)

            ap_modified, ap_new = build_ap_files(ap_read, ap_items, messages)
            modified.update(ap_modified)
            new.update(ap_new)
    has_nothing = (
        any(_reward(p) == NOTHING_ACTOR for p in plan['placements'])
        or any(r.get('actor') == NOTHING_ACTOR for r in ap_records(settings))
    )
    if has_nothing:
        from oot_rando.patching.nothing_item import build_nothing_files
        report('Building Nothing dummy reward actor…')
        messages = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)

        def nothing_read(path):
            return modified[path] if path in modified else decompress(read(path), dictionaries_)

        nothing_modified, nothing_new = build_nothing_files(nothing_read, messages)
        modified.update(nothing_modified)
        new.update(nothing_new)
    # Songs in chests or as pickups (and song fake traps): drawn as Sheik's harp in their colour
    # (patching/song_models.py). Built before fake_traps so song traps inherit the tinted harp model.
    from oot_rando.catalog.traps import actor_trap, is_trap_actor, model_actor

    def _harp_song(placement):
        reward = _reward(placement)
        if reward in song_models.SONG_HARPS:
            return reward
        if is_trap_actor(reward):
            lender = model_actor(actor_trap(reward))
            if lender in song_models.SONG_HARPS:
                return lender
        return None

    harp_songs = sorted({s for p in plan['placements'] if p['form'] in ('chest', 'world')
                         for s in (_harp_song(p),) if s is not None})
    plan['song_models'] = {song: song_models.project_of(song) for song in harp_songs}
    if harp_songs:
        report(f'Building {len(harp_songs)} song harps (custom emblem per song)…')
        harp_modified, harp_new = song_models.build_files(
            lambda path: modified[path] if path in modified else decompress(read(path), dictionaries_), harp_songs)
        modified.update(harp_modified)
        new.update(harp_new)
    # Fake item traps: the imitation items, their freeze sensor and texts (patching/fake_traps.py).
    from oot_rando.patching.fake_traps import build_trap_files, placed_traps, trap_records
    traps = placed_traps(plan['placements'])
    if traps:
        plan['fake_traps'] = trap_records(traps)
        report(f'Building {len(traps)} fake item traps…')
        messages = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)

        def trap_read(path):
            return modified[path] if path in modified else decompress(read(path), dictionaries_)

        trap_modified, trap_new = build_trap_files(trap_read, traps, messages)
        modified.update(trap_modified)
        new.update(trap_new)
    tokens = sorted(set(plan['progressive']['tokens'].values()) | {n['token'] for n in natives})
    plan['progressive']['actors'] = tokens
    if tokens:
        report(f'Building {len(tokens)} progressive items (next level once found)…')
        from oot_rando.patching.progressive import build_token_files
        messages = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)

        def token_read(path):
            return modified[path] if path in modified else decompress(read(path), dictionaries_)

        token_modified, token_new = build_token_files(token_read, tokens, messages)
        modified.update(token_modified)
        new.update(token_new)
    from oot_rando.patching import bow_gated_arrows
    bg_messages = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)

    def bow_gate_read(path):
        return modified[path] if path in modified else decompress(read(path), dictionaries_)

    bg_modified, bg_new = bow_gated_arrows.build_held_arrow_files(bow_gate_read, bg_messages)
    modified.update(bg_modified)
    new.update(bg_new)
    if settings.full.get('multi_piece_forging'):
        from oot_rando.catalog import forging as _forging_cat
        from oot_rando.patching import forging_adapter
        active_recipes = _forging_cat.active_recipes(settings.full)
        membership_card = bool(settings.full.get('forging_membership_card', True))
        adult_bunny_hood = bool(settings.full.get('forging_core_items', True))
        part_specs = forging_adapter.part_specs(active_recipes)
        report(f'Building {len(active_recipes)} forging recipes ({len(part_specs)} parts)…')

        def forge_read(path):
            return modified[path] if path in modified else decompress(read(path), dictionaries_)

        fg_modified, fg_new = forging_adapter.build_part_files(
            forge_read,
            active_recipes,
            bg_messages,
            membership_card=membership_card,
            adult_bunny_hood=adult_bunny_hood,
        )
        modified.update(fg_modified)
        new.update(fg_new)
        plan['forging'] = {
            'recipes': [r.id for r in active_recipes],
            'parts': [p['actor'] for p in part_specs],
            'cost_tier': settings.full.get('forging_cost_tier', 'normal'),
            'membership_card': membership_card,
            'adult_bunny_hood': adult_bunny_hood,
        }
    for resource, edits in sorted(event_changes.items()):
        report('Event: ' + resource.split('/')[-1])
        modified[resource] = patch_event_params(decompress(read(resource), dictionaries_), edits)
    # Fire Arrows shuffled: the sun-shot cutscene binds the pickup now in their place.
    fire_actor = fire_arrows.placed_actor(plan['placements'])
    if fire_actor:
        flow = fire_arrows.CUTSCENE_FLOW
        raw = modified.get(flow)
        modified[flow] = fire_arrows.retarget_cutscene(
            raw if raw is not None else decompress(read(flow), dictionaries_), fire_actor)
        plan['fire_arrow_cutscene'] = {'flow': flow, 'actor': fire_actor}
    if SARIA_GIFT_FLOW in event_changes:
        # Saria's gift is in the pouch before its get window (and ActionGuide) runs.
        modified[SARIA_GIFT_FLOW], _ = saria_add_before_display(modified[SARIA_GIFT_FLOW])
    markers, saved_flags = defaultdict(dict), {}
    shuffled_ids = {p['id'] for p in plan['placements']}
    for gid, entry in sorted(plan['matches'].items()):
        event_variants = [v for v in entry['variants'] if 'event' in v]
        if not event_variants:
            continue
        if entry.get('source') == 'song' and gid not in shuffled_ids:
            continue   # vanilla songs: no collection marker (their cutscene only loses its minigame)
        if entry.get('native_flag'):
            # Business scrubs save their own flag once the purchase succeeded
            # (a marker after the sub-flow would also fire on "No").
            entry['tracking_flag'] = entry['native_flag']
            continue
        flag = 'RandoCheck.' + settings_identity(settings)[:16] + '.' + gid
        entry['tracking_flag'] = flag
        saved_flags[flag] = False
        for variant in event_variants:
            old = markers[variant['resource']].get(variant['event'])
            if old and old != flag:
                raise ValueError('Two checks share the same collection event.')
            markers[variant['resource']][variant['event']] = flag
    plan['collection_markers'] = {}
    for resource, events in sorted(markers.items()):
        raw = modified.get(resource)
        if raw is None:
            raw = decompress(read(resource), dictionaries_)
        modified[resource], plan['collection_markers'][resource] = add_collection_markers(raw, events)
    # Songs: text-only gets, song cutscenes without their melody teaching, windmill
    # trigger on the check's own flag (patching/song_adapter.py).
    song_inputs = [{'source': p['source'], 'ap': p['ap_locations'], 'before': p['before'], 'after': p['after'],
                    'variants': [{'resource': x['resource'], 'event': x['event']} for x in p['patches']
                                 if 'event' in x and 'after' not in x]}
                   for p in plan['placements'] if p['form'] == 'event']
    song_flags = {e['ap'][0]: e['tracking_flag'] for e in plan['matches'].values()
                  if e.get('source') == 'song' and e.get('tracking_flag') and e['ap']}
    plan['song_flows'] = plan_song_flows(song_inputs, song_flags, settings.full.get('shuffle_song_items'),
                                         lambda stem: event_paths(members, stem),
                                         lambda resource, event: site_kind(decompress(read(resource), dictionaries_),
                                                                           event))
    for resource, ops in plan['song_flows'].items():
        raw = modified.get(resource)
        if raw is None:
            raw = decompress(read(resource), dictionaries_)
        modified[resource] = patch_song_flow(raw, ops)
    if any(ops.get('teaching') for ops in plan['song_flows'].values()):
        # Link's own tune without the melody being added (song_adapter.add_teaching_entries).
        from oot_rando.patching.song_adapter import TEACHING_FLOW_PATH, add_teaching_entries
        if TEACHING_FLOW_PATH in modified:
            raise ValueError('Ocarina teaching flow already modified.')
        modified[TEACHING_FLOW_PATH] = add_teaching_entries(decompress(read(TEACHING_FLOW_PATH), dictionaries_))
    # Cutscene gifts: the shuffled item is given (and shown in Link's hands) once back
    # in game, after the cutscene (pilot flows only).
    plan['gift_get'] = {}
    for resource, spec in sorted(GIFT_AFTER_CUTSCENE.items()):
        if resource not in event_changes:
            continue
        modified[resource], bypass = bypass_cutscene_gift(modified[resource], spec['event'])
        target = spec['flow']
        raw = modified.get(target)
        if raw is None:
            raw = decompress(read(target), dictionaries_)
        modified[target], given = give_gift_after(raw, spec['after'], bypass['actor'], bypass['flag'])
        plan['gift_get'][resource] = {'event': spec['event'], 'actor': bypass['actor'], 'flag': bypass['flag'],
                                      'flow': target, 'after': spec['after'], 'call': given['call']}
    # Token gifts whose flow never reaches an item get convert their token themselves.

    if settings.in_game_toasts:
        # Patch Dm_SY_GetInEvent before hook_sites so GetInEvent_Goron / GetInEvent_Zeldaletter
        # already reach ActionGuide in both _build_full and verify().
        from oot_rando.patching import toast_pickups
        modified[toast_pickups.DM_SY_GET_IN_EVENT_FLOW], plan['dm_sy_get_in_event_toast'] = (
            toast_pickups.patch_dm_sy_get_in_event(
                modified.get(toast_pickups.DM_SY_GET_IN_EVENT_FLOW)
                or decompress(read(toast_pickups.DM_SY_GET_IN_EVENT_FLOW), dictionaries_)
            )
        )

    def current_flow(name):
        path = flow_path(name)
        if path in modified:
            return modified[path]
        return decompress(read(path), dictionaries_) if path in members else None

    holders = [p for p in plan['placements'] if p['id'] in plan['progressive']['tokens']] + natives
    token_sources = [[(patch['resource'], patch['event']) for patch in placement['patches'] if 'event' in patch]
                     for placement in holders]
    plan['progressive']['hooks'] = hook_sites(token_sources, current_flow, covered=plan['gift_get'])
    for resource, events in sorted(plan['progressive']['hooks'].items()):
        modified[resource] = add_converter_calls(current_flow(flow_name(resource)), events, flow_name(resource))
    if saved_flags:
        raw = modified.get(GAMEDATA)
        if raw is None:
            raw = decompress(read(GAMEDATA), dictionaries_)
        modified[GAMEDATA] = add_saved_flags(raw, saved_flags)
    # Shuffled shelves are sold once at SHOP_PRICE (10r) with vanilla sold-out gates cleared.
    shop_edits = shop_stock_edits(repeatables, maps)
    if shop_edits:
        pouch_path = RSDB_FILES['PouchActorInfo']
        pouch_raw = modified[pouch_path] if pouch_path in modified else decompress(read(pouch_path), dictionaries_)
        shop_prices = {
            row['__RowId']: int(row['BuyingPrice'])
            for row in byml_codec.load(pouch_raw)['root']
            if isinstance(row, dict) and str(row.get('__RowId', '')).startswith('Shop_') and 'BuyingPrice' in row
        }
        for seller, slots in sorted(shop_edits.items()):
            path = 'Pack/Actor/' + seller + '.pack.zs'
            if path in modified or path in new:
                raise ValueError('Shopkeeper pack already modified: ' + seller)
            modified[path], _ = limit_shop_stock(
                decompress(read(path), dictionaries_), slots, vanilla_prices=shop_prices
            )
    # Tier 4: Cow shuffle adapter (per-cow cloned actor packs, ReplaceEventParam & banc Gyaml swaps;
    # EventSetting/EventFlow/GameAnalyzedEventInfo/flags are finalized right after complete_event_info).
    from oot_rando.patching import cow_adapter
    from oot_rando.patching import chest_flags as _cow_rows
    cow_settings_raw = (modified[_cow_rows.EVENT_SETTINGS] if _cow_rows.EVENT_SETTINGS in modified
                        else decompress(read(_cow_rows.EVENT_SETTINGS), dictionaries_))
    cow_settings_rows = {row['__RowId']: row for row in Byml(cow_settings_raw).root}
    cow_records = cow_adapter.plan_records(
        plan['placements'], extra, lambda p: maps[p]['root'], settings_identity(settings), cow_settings_rows
    )
    if cow_records:
        report(f'Building {len(cow_records)} shuffled cows…')
        for resource, edits in sorted(cow_adapter.map_edits(cow_records).items()):
            if resource not in raw_maps:
                sources[resource] = sha256(maps[resource]['compressed'])
            raw_maps[resource] = patch_strings(raw_maps.get(resource, maps[resource]['raw']), edits)
        for r in cow_records:
            plan['matches'][r['id']]['tracking_flag'] = r['flag']
        plan['cows'] = cow_records

    from oot_rando.patching import item_effects
    from oot_rando.catalog.souls import soul_actor as _soul_actor
    from oot_rando.catalog.ap_items import ap_actor as _ap_actor
    pouch_effect_actors = (
        [_soul_actor(i) for i in plan['souls']['items']]
        + [r['actor'] for r in plan['key_items']]
        + ([_ap_actor(i) for i in ap_items] if settings.archipelago is not None and ap_items else [])
        + list(tokens)
        + [f'Item_Held_{el}' for el in bow_gated_arrows.ELEMENTS]
        + (list(plan['forging']['parts']) if plan.get('forging') else [])
        + [s for s in harp_songs if any(_reward(p) == s and p['form'] in ('chest', 'world') for p in plan['placements'])]
        + ([MASTER_SWORD_ACTOR] if settings.full.get('shuffle_master_sword') else [])
    )
    effect_users = item_effects.apply_pouch_effects(
        lambda path: modified[path] if path in modified else decompress(read(path), dictionaries_),
        modified, new, pouch_effect_actors)

    derived = derived_actors(p['after'] for p in plan['placements'] + natives)
    from oot_rando.patching.source_textures import (
        build_files as build_source_texture_files,
        collect_skulltula_source_records,
        persist_skulltula_dead_flags,
    )
    gs_source_records = collect_skulltula_source_records(plan, maps, raw_maps, options=settings.full)
    if derived or repeatables or cow_records or gs_source_records:
        report(f'Building {len(derived)} derived actors (freestanding and shop items)…')
        packs = {}

        def read_pack(actor):
            if actor not in packs:
                path = 'Pack/Actor/' + actor + '.pack.zs'
                if path in new:      # generated pack (soul): derive world/shop forms from it
                    packs[actor] = sarc(new[path][0])
                elif path in modified:   # song repointed to its harp
                    packs[actor] = sarc(modified[path])
                else:
                    packs[actor] = sarc(decompress(read(path), dictionaries_)) if path in members else None
            return packs[actor]

        documents = {name: byml_codec.load(modified[path] if path in modified
                                           else decompress(read(path), dictionaries_))
                     for name, path in RSDB_FILES.items()}
        actor_info_by_id = {row['__RowId']: row for row in documents['ActorInfo']['root']}
        for actor in derived:
            new['Pack/Actor/' + actor + '.pack.zs'] = build_pack(
                actor, read_pack, byml_codec, actor_info_by_id=actor_info_by_id)
        add_rsdb_rows({name: document['root'] for name, document in documents.items()}, derived)
        tables = {name: document['root'] for name, document in documents.items()}

        def repeat_read_raw(path):
            return modified[path] if path in modified else decompress(read(path), dictionaries_)

        # Minor pot/crate/bush/rock drops MUST keep seamless DefaultAutoGet pickups
        # (never PlayGetEventManyTimes=True / MEDIUM_GET_TYPE) so Link never suffers
        # momentary Dm_SY_Get freezes and full-wallet/no-magic/full-heart drops still
        # set Rando.Check.* on spawn for keep_minor_when_full and companion toasts.
        new.update(build_repeatable_packs(
            repeatables, read_pack, repeat_read_raw, tables,
            progress=report,
        ))
        effect_users |= item_effects.apply_world_major_effects(
            new, tables['ActorInfo'], derived, repeatables)
        report('Building unchecked source textures…')
        for rec in gs_source_records:
            for variant in rec.get('variants', ()):
                res = variant['resource']
                if res not in raw_maps and res in maps and 'compressed' in maps[res]:
                    sources[res] = sha256(maps[res]['compressed'])
        skip_castle_tex = bool((settings.full or {}).get('skip_child_zelda'))
        textured_repeatables = (
            [r for r in repeatables if not str(r.get('id', '')).startswith('HyruleCastle#')]
            if skip_castle_tex else repeatables
        )
        new.update(build_source_texture_files(
            textured_repeatables + gs_source_records, maps, raw_maps, read_pack, repeat_read_raw, tables))
        if cow_records:
            new.update(cow_adapter.build_cow_packs(cow_records, read_pack, tables))
        for name, path in RSDB_FILES.items():
            modified[path] = byml_codec.dump(documents[name])
    if effect_users:
        def _effect_read_raw(path):
            return modified[path] if path in modified else decompress(read(path), dictionaries_)

        modified[item_effects.ELINK_PATH] = item_effects.patch_elink_table(
            _effect_read_raw(item_effects.ELINK_PATH), effect_users)
        new.update(item_effects.build_effect_banks(_effect_read_raw, effect_users))
        if item_effects.EFFECT_FILE_INFO_PATH in members:
            modified[item_effects.EFFECT_FILE_INFO_PATH] = item_effects.patch_effect_file_info(
                _effect_read_raw(item_effects.EFFECT_FILE_INFO_PATH), effect_users)
        plan['item_effects'] = sorted(effect_users)
    plan['skulltula_sources'] = gs_source_records
    if repeatables or gs_source_records:
        raw = modified.get(GAMEDATA)
        if raw is None:
            raw = decompress(read(GAMEDATA), dictionaries_)
        if repeatables:
            raw, plan['repeatable_flags'] = register_repeatable_flags(raw, repeatables)
        if gs_source_records:
            raw = persist_skulltula_dead_flags(raw, gs_source_records)
        modified[GAMEDATA] = raw
    plan['master_sword_flows'] = {}
    for path in special_item_shuffle.flow_paths(settings.full, members):
        raw = modified.get(path)
        if raw is None:
            raw = decompress(read(path), dictionaries_)
        modified[path], details = special_item_shuffle.patch_flow(path, raw)
        plan['master_sword_flows'][path] = details
    plan['derived_actors'] = derived + sorted(repeatable_actors)
    plan['logic_world_version'] = data.version
    plan['logic_world_sha256'] = data.fingerprint()
    return plan, modified, new
