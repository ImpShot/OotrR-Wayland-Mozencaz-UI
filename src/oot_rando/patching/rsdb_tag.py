"""Maintain ``RSDB/Tag.Product.111.rstbl.byml.zs`` parity for all randomized & derived actors.

Switch 2 Ocarina of Time's ``DropMgr`` allocates a fixed **64-slot** pre-reservation pool
(``DropMgr + 0x50..+0x638``, capacity ``64`` at ``DropMgr + 0x654``). Whenever an actor
with a ``DropComponent`` loads within its ``LoadRadius`` (``180 m`` for pots, covering an
entire town scene such as ``Market_Child``), ``DropComponent::onLoad`` calls
``DropTable::selectPreReserve``:

1. Common drops listed in ``DropGlobalParam.SharePreLoadActorList`` (14 actors sharing 24
   pre-loaded instances: basic rupees, recovery heart, small magic jar, small arrow bundle,
   bombs, bombchus, deku sticks/nuts/seeds, fairy, bug) bypass per-container slot
   reservation.
2. Every other drop actor queries ``TagMgr::hasTag(actor, "skipDropPreLoad")`` against
   ``RSDB/Tag.Product.111.rstbl.byml.zs``. In vanilla, all 41 chest and special drop
   actors carry ``skipDropPreLoad`` so they reserve **zero** ``DropMgr`` slots on load and
   instead spawn on demand inside ``DropComponent::dropFromDeath`` when opened or broken.

Without ``RSDB/Tag`` entries for ``Obj_RandoOnce_*``, ``Obj_Rando_*``, ``Obj_RandoDrop_*``,
``*_GS``, and shuffled chest rewards, every randomized container and chest permanently
consumes one of the 64 ``DropMgr`` slots while loaded. Once a dense scene exceeds 64
non-shared drop containers (such as ``Market_Child`` with 54 pots/crates + 14 Treasure
Chest Shop chests + 1 Guard House Gold Skulltula = 69), the farthest containers loaded
last (such as the 3 Market Back Alley pots) fail ``DropMgr::createDrop`` on load and
shatter completely empty with ``Bool64bitKey = True`` and zero item drop.

Additionally, cloned source containers and cows (``Obj_RandoSource_<hex>``,
``Animal_Cow_Rando_<slug>``) must inherit their base actor's ``RSDB/Tag`` bitset
(``Pot``, ``HitPlayerRollingContacting``, ``LiftGrass``, ``ObjectEffectiveHookshot``,
``CallEnvSoundTree``, ``NotThroughNpc``, etc.) so engine tag queries treat them
identically to their vanilla counterparts.
"""
from __future__ import annotations

import struct

from oot_rando.catalog.traps import SENSOR_ACTOR
from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_resources import Byml, sarc
from oot_rando.game.item_forms import (
    NATIVE_WORLD,
    WORLD_CANONICAL,
    canonical_of,
    is_derived,
    pack_path,
)
from oot_rando.patching.soul_adapter import RSDB_FILES

RSDB_TAG = 'RSDB/Tag.Product.111.rstbl.byml.zs'
ACTOR_PREFIX = 'Work/Actor/'
ACTOR_SUFFIX = '.engine__actor__ActorParam.gyml'
SKIP_DROP_PRELOAD_TAG = 'skipDropPreLoad'

# Exact 14 actors in GameParameter/DropGlobalParam/Default.game__drop__DropGlobalParam.bgyml
# -> SharePreLoadActorList (24 shared preloaded instances). Keep their vanilla tag sets
# without adding skipDropPreLoad so vanilla shared drops continue using the shared pool.
SHARE_PRELOAD_ACTORS = frozenset((
    'Animal_Insect',
    'Obj_ArrowBundle_Small',
    'Obj_Bomb',
    'Obj_Bombchu',
    'Obj_DekuNut',
    'Obj_DekuSeed',
    'Obj_DekuStick',
    'Obj_Fairy',
    'Obj_Heart',
    'Obj_MagicJar_Small',
    'Obj_Rupee_Blue',
    'Obj_Rupee_Green',
    'Obj_Rupee_Purple',
    'Obj_Rupee_Red',
))

# Pickup-specific tags safe to inherit onto derived world/drop/shop rewards (explicitly
# excluding model-donor enemy/NPC tags like GhostNpc from Obj_Spirit_Poe).
SAFE_PICKUP_TAGS = frozenset((
    'LetterBottle',
    'LifeHearingItem',
    'Rupee',
    'Token_Gold',
))

SOURCE_CLONE_PREFIXES = ('Obj_RandoSource_', 'Animal_Cow_Rando_')
SHOP_DERIVED_PREFIXES = ('Shop_Rando_', 'Shop_RandoOnce_')


def actor_triple(actor: str) -> tuple[str, str, str]:
    return (ACTOR_PREFIX, actor, ACTOR_SUFFIX)


def build_rank_table(bit_table: bytes | bytearray, n_entries: int, n_tags: int) -> bytes:
    """Build ``RSDB/Tag`` ``RankTable`` (per-tag cumulative popcount at 32-entry block boundaries)."""
    words_per_tag = (n_entries + 31) // 32
    rank = bytearray(n_tags * words_per_tag * 4)
    for t_idx in range(n_tags):
        acc = 0
        row_base = t_idx * words_per_tag
        for b in range(words_per_tag):
            start = b * 32
            end = min(n_entries, start + 32)
            for i in range(start, end):
                bpos = i * n_tags + t_idx
                acc += (bit_table[bpos >> 3] >> (bpos & 7)) & 1
            struct.pack_into('<I', rank, (row_base + b) * 4, acc)
    return bytes(rank)


def decode_tag_table(raw: bytes):
    """Decode ``RSDB/Tag`` BYML into ``(doc, tag_list, entries_by_triple, keep_triples)``."""
    doc = byml_codec.load(raw)
    root = doc['root']
    path_list = root['PathList']
    tag_list = list(root['TagList'])
    bit_table = root['BitTable']
    if len(path_list) % 3 != 0:
        raise ValueError('Invalid RSDB/Tag PathList length.')
    n_entries = len(path_list) // 3
    n_tags = len(tag_list)
    entries: dict[tuple[str, str, str], set[str]] = {}
    keep_triples: set[tuple[str, str, str]] = set()
    for i in range(n_entries):
        triple = (path_list[3 * i], path_list[3 * i + 1], path_list[3 * i + 2])
        tags = {
            tag_list[t]
            for t in range(n_tags)
            if (bit_table[(i * n_tags + t) >> 3] >> ((i * n_tags + t) & 7)) & 1
        }
        entries[triple] = tags
        if not tags:
            keep_triples.add(triple)
    return doc, tag_list, entries, keep_triples


def encode_tag_table(
    doc: dict,
    tag_list: list[str],
    entries: dict[tuple[str, str, str], set[str]],
    keep_triples: set[tuple[str, str, str]] | frozenset[tuple[str, str, str]] = frozenset(),
) -> bytes:
    """Encode ``entries`` back into a sorted ``RSDB/Tag`` v7 BYML binary."""
    tag_index = {tag: idx for idx, tag in enumerate(tag_list)}
    active_triples = sorted(
        (triple for triple, tags in entries.items() if tags or triple in keep_triples),
        key=lambda tr: tr[0] + tr[1] + tr[2],
    )
    n_entries = len(active_triples)
    n_tags = len(tag_list)
    path_list: list[str] = []
    bit_table = bytearray((n_entries * n_tags + 7) // 8)
    for i, triple in enumerate(active_triples):
        path_list.extend(triple)
        for tag in entries[triple]:
            t_idx = tag_index[tag]
            bpos = i * n_tags + t_idx
            bit_table[bpos >> 3] |= 1 << (bpos & 7)
    rank_table = build_rank_table(bit_table, n_entries, n_tags)
    return byml_codec.dump({
        'endian': doc['endian'],
        'version': doc['version'],
        'root': {
            'BitTable': bytes(bit_table),
            'PathList': path_list,
            'RankTable': rank_table,
            'TagList': list(tag_list),
        },
    })


def _actor_from_pack_path(path: str) -> str | None:
    if path.startswith('Pack/Actor/') and path.endswith('.pack.zs'):
        return path[len('Pack/Actor/'):-len('.pack.zs')]
    return None


def _parent_actor_from_pack(pack_bytes: bytes, actor: str, template_path: str | None = None) -> str | None:
    files = sarc(pack_bytes)
    ap_path = f'Actor/{actor}.engine__actor__ActorParam.bgyml'
    if ap_path in files:
        parent = byml_codec.load(files[ap_path])['root'].get('$parent')
        inner = pack_path(parent) if isinstance(parent, str) else None
        if inner and inner.startswith('Actor/') and inner.endswith('.engine__actor__ActorParam.bgyml'):
            base = inner[len('Actor/'):-len('.engine__actor__ActorParam.bgyml')]
            if base != actor:
                return base
    return _actor_from_pack_path(template_path or '')


def _collect_map_drop_actors(raw_maps: dict[str, bytes]) -> set[str]:
    drop_actors: set[str] = set()
    for raw in raw_maps.values():
        root = Byml(raw).root
        if not isinstance(root, dict):
            continue
        for actor_obj in root.get('Actors') or ():
            if not isinstance(actor_obj, dict):
                continue
            dyn = actor_obj.get('Dynamic')
            if isinstance(dyn, dict):
                drop_actor = dyn.get('Drop__DropActor')
                if isinstance(drop_actor, str) and drop_actor:
                    drop_actors.add(drop_actor)
    return drop_actors


def apply(extra_raw: dict, raw_maps: dict, new_files: dict, read_raw_zs) -> dict:
    """Patch ``RSDB/Tag.Product.111.rstbl.byml.zs`` into ``extra_raw`` and return summary stats."""
    tag_source = extra_raw.get(RSDB_TAG)
    if tag_source is None:
        tag_source = read_raw_zs(RSDB_TAG)
    doc, tag_list, entries, keep_triples = decode_tag_table(tag_source)
    if SKIP_DROP_PRELOAD_TAG not in tag_list:
        raise ValueError(f'Missing {SKIP_DROP_PRELOAD_TAG} in RSDB/Tag TagList.')

    actor_info_raw = extra_raw.get(RSDB_FILES['ActorInfo']) or read_raw_zs(RSDB_FILES['ActorInfo'])
    pouch_info_raw = extra_raw.get(RSDB_FILES['PouchActorInfo']) or read_raw_zs(RSDB_FILES['PouchActorInfo'])
    actor_info_ids = {
        row['__RowId']
        for row in byml_codec.load(actor_info_raw)['root']
        if isinstance(row, dict) and '__RowId' in row
    }
    pouch_actor_ids = {
        row['__RowId']
        for row in byml_codec.load(pouch_info_raw)['root']
        if isinstance(row, dict) and '__RowId' in row
    }

    vanilla_actor_tags: dict[str, frozenset[str]] = {
        triple[1]: frozenset(tags)
        for triple, tags in entries.items()
        if triple[0] == ACTOR_PREFIX and triple[2] == ACTOR_SUFFIX
    }

    generated_packs: dict[str, tuple[bytes, str | None]] = {}
    for path, item in sorted(new_files.items()):
        actor = _actor_from_pack_path(path)
        if actor and actor in actor_info_ids:
            raw_sarc, template = item if isinstance(item, tuple) else (item, None)
            generated_packs[actor] = (raw_sarc, template)

    source_cloned = 0
    shop_cloned = 0
    drop_tagged = 0

    # Pass 1: Non-Once generated actors so Obj_RandoOnce_* templates built on Obj_Rando_* or *_GS
    # can inherit their resolved safe pickup tags in Pass 2.
    pass_order = sorted(
        generated_packs,
        key=lambda a: (1 if a.startswith(('Obj_RandoOnce_', 'Shop_RandoOnce_')) else 0, a),
    )

    resolved_tags: dict[str, set[str]] = {}
    for actor in pass_order:
        pack_bytes, template_path = generated_packs[actor]
        if actor == SENSOR_ACTOR:
            continue
        if actor.startswith(SOURCE_CLONE_PREFIXES):
            base_actor = _parent_actor_from_pack(pack_bytes, actor, template_path)
            tags = set(vanilla_actor_tags.get(base_actor or '', ()))
            tags.discard(SKIP_DROP_PRELOAD_TAG)
            resolved_tags[actor] = tags
            entries[actor_triple(actor)] = set(tags)
            source_cloned += 1
            continue
        if actor.startswith(SHOP_DERIVED_PREFIXES):
            tpl_actor = _actor_from_pack_path(template_path or '')
            base_tags = resolved_tags.get(tpl_actor or '')
            if base_tags is None:
                base_tags = set(vanilla_actor_tags.get(tpl_actor or '', ()))
            tags = set(base_tags) & SAFE_PICKUP_TAGS
            resolved_tags[actor] = tags
            if tags:
                entries[actor_triple(actor)] = set(tags)
            shop_cloned += 1
            continue

        # Generated pickup / chest / world / repeatable / GS drop reward actor:
        tags = {SKIP_DROP_PRELOAD_TAG}
        if actor.endswith('_GS') and (actor[:-3] in vanilla_actor_tags or actor[:-3] in WORLD_CANONICAL):
            base_world = actor[:-3]
            tags |= (set(vanilla_actor_tags.get(base_world, ())) | {'Token_Gold'}) & SAFE_PICKUP_TAGS
        elif actor.startswith('Obj_RandoOnce_'):
            tpl_actor = _actor_from_pack_path(template_path or '')
            base_tags = resolved_tags.get(tpl_actor or '')
            if base_tags is None:
                base_tags = set(vanilla_actor_tags.get(tpl_actor or '', ()))
            tags |= set(base_tags) & SAFE_PICKUP_TAGS
        elif actor.startswith(('Obj_RandoDrop_', 'Obj_RandoWaterDrop_')):
            canon = canonical_of(actor)
            native_world = NATIVE_WORLD.get(canon, '')
            tags |= (
                set(vanilla_actor_tags.get(canon, ()))
                | set(vanilla_actor_tags.get(native_world, ()))
            ) & SAFE_PICKUP_TAGS
        else:
            canon = canonical_of(actor) if is_derived(actor) else actor
            tags |= set(vanilla_actor_tags.get(canon, ())) & SAFE_PICKUP_TAGS

        resolved_tags[actor] = tags
        entries[actor_triple(actor)] = set(tags)
        drop_tagged += 1

    # Pass 3: Ensure every non-shared reward actor placed into Dynamic.Drop__DropActor across
    # patched maps (e.g. vanilla event-only Item_Medal_*, Item_Mask_*, Item_Ocarina_*,
    # Obj_Heart_Container, Item_Bottle*, Dm_Item_Sheik_Harp placed into chests) also carries
    # skipDropPreLoad so chests never exhaust DropMgr's 64-slot pool either.
    vanilla_drop_tagged = 0
    for drop_actor in sorted(_collect_map_drop_actors(raw_maps)):
        if (
            drop_actor not in actor_info_ids
            or drop_actor in SHARE_PRELOAD_ACTORS
            or drop_actor.startswith('Shop_')
            or drop_actor.startswith(SOURCE_CLONE_PREFIXES)
        ):
            continue
        is_reward = (
            drop_actor in pouch_actor_ids
            or drop_actor.startswith(('Obj_Rando', 'Item_', 'TBox_', 'Tbox_', 'Dm_Item_'))
            or drop_actor.endswith('_GS')
        )
        if not is_reward:
            continue
        triple = actor_triple(drop_actor)
        cur = entries.setdefault(triple, set())
        if SKIP_DROP_PRELOAD_TAG not in cur:
            cur.add(SKIP_DROP_PRELOAD_TAG)
            vanilla_drop_tagged += 1

    extra_raw[RSDB_TAG] = encode_tag_table(doc, tag_list, entries, keep_triples=keep_triples)
    return {
        'drop_actors_tagged': drop_tagged,
        'vanilla_drop_actors_tagged': vanilla_drop_tagged,
        'source_actors_cloned': source_cloned,
        'shop_actors_cloned': shop_cloned,
    }
