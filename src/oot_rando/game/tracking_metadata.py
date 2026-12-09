"""Seed-bound collection references and observed-inventory rules, without game writes."""
from pathlib import PurePosixPath

from oot_rando.formats.inspect_resources import Byml, sarc
from oot_rando.game.remake_world import ACTOR_ITEMS, PROGRESSIVE, ZONE_LABELS
from oot_rando.catalog.hashing import murmur3
from oot_rando.catalog.keys import APPLIED_PREFIX, BOSS_KEY_DUNGEONS, RING_DUNGEONS, TRACKED_BOSS_KEYS
from oot_rando.catalog.souls import soul_actor, soul_item, soul_label
from oot_rando.game.item_forms import resolve_components, pack_path
from oot_rando.formats import byml_codec
import copy

GAMEDATA = 'GameData/GameDataList.Product.110.byml.zs'


def _add_saved_scalars(raw, section, values, coerce, collision_label):
    document = byml_codec.load(raw)
    data, meta = document['root']['Data'], document['root']['MetaData']
    known = {int(e['Hash']) for entries in data.values() for e in entries if 'Hash' in e}
    template = next(e for e in data[section] if e.get('SaveFileIndex') == 0 and e.get('ResetTypeValue') == 8)
    for name, default in sorted(values.items()):
        key = murmur3(name)
        if key in known:
            raise ValueError(f'{collision_label} collision: {name}')
        entry = copy.deepcopy(template)
        entry.update(Hash=byml_codec.U32(key), DefaultValue=coerce(default))
        data[section].append(entry)
        known.add(key)
    grown = 8 * len(values)
    meta['SaveDataSize'][0] += grown
    meta['SaveDataOffsetPos'][0] += grown
    meta['AllDataSaveSize'] += grown
    meta['AllDataSaveOffset'] += grown
    return byml_codec.dump(document)


def add_saved_flags(raw, flags):
    """Register exact bools in progress.sav and account for their eight-byte records."""
    if not flags:
        return raw
    return _add_saved_scalars(raw, 'Bool', flags, bool, 'Tracking flag')


def add_saved_ints(raw, values):
    """Register exact signed 32-bit ints in progress.sav and account for their eight-byte records."""
    if not values:
        return raw
    return _add_saved_scalars(raw, 'Int', values, int, 'Saved int')


def add_saved_floats(raw, values):
    """Register exact 32-bit floats in progress.sav and account for their eight-byte records."""
    if not values:
        return raw
    return _add_saved_scalars(raw, 'Float', values, float, 'Saved float')

# Items the tracker only reads, for the logic: the trade quests, masks, beans and filled bottles.
# They are not in ACTOR_ITEMS (the items the randomizer places), so without this list the
# tracker never looks for their IsGet flags and the logic counts them as unreadable. Every name
# below was found in the game's save layout with tools/find_flags.py (2026-11-29); a flag that a
# save lacks is simply not read (see ``inventory`` below).
TRADE_ACTORS = {
    # Young Link: the egg, and the masks (worn as armour: Armor_Child_Mask_*)
    'Item_WeirdEgg': 'Weird Egg',
    'Armor_Child_Mask_Keaton': 'Keaton Mask', 'Armor_Child_Mask_Skull': 'Skull Mask',
    'Armor_Child_Mask_Spooky': 'Spooky Mask', 'Armor_Child_Mask_Bunny': 'Bunny Hood',
    'Armor_Child_Mask_Truth': 'Mask of Truth', 'Armor_Child_Mask_Goron': 'Goron Mask',
    'Armor_Child_Mask_Zora': 'Zora Mask', 'Armor_Child_Mask_Gerudo': 'Gerudo Mask',
    # Adult Link (the game calls Cojiro "CojiroCucco" and the Odd Potion "OddPowder")
    'Item_PocketEgg': 'Pocket Egg', 'Item_PocketCucco': 'Pocket Cucco', 'Item_CojiroCucco': 'Cojiro',
    'Item_OddMushroom': 'Odd Mushroom', 'Item_OddPowder': 'Odd Potion',
    'Item_PoacherSaw': 'Poachers Saw', 'Item_BrokenSword': 'Broken Sword',
    'Item_Prescription': 'Prescription', 'Item_EyeballFrog': 'Eyeball Frog', 'Item_EyeDrop': 'Eyedrops',
    'Item_ClaimCheck': 'Claim Check',
    # Beans and bottles that hold something (each still counts as a bottle in the logic)
    'Item_MagicBean': 'Magic Bean',
    'Item_Bottle_RedPotion': 'Bottle with Red Potion', 'Item_Bottle_GreenPotion': 'Bottle with Green Potion',
    'Item_Bottle_BluePotion': 'Bottle with Blue Potion', 'Item_Bottle_BlueFire': 'Bottle with Blue Fire',
    'Item_Bottle_Bug': 'Bottle with Bugs', 'Item_Bottle_Fish': 'Bottle with Fish',
    'Item_Bottle_Fairy': 'Bottle with Fairy', 'Item_Bottle_Poe': 'Bottle with Poe',
    'Item_Bottle_BigPoe': 'Bottle with Big Poe',
    # Bombchus and the Scarecrow's song
    'Item_Bombchu': 'Bombchus', 'Item_Melody_ScarecrowSong': 'Scarecrow Song',
}

# Items the save holds as a number: the logic gets the exact count, so a check that needs more
# shows blocked, not "logic unknown" (found with tools/find_flags.py, 2026-11-29).
COUNTERS = {'Gold Skulltula Token': 'PouchData.Item_Token_Gold.StockNum'}

ITEM_LABELS = {
    'Rupee (1)': 'Green Rupee', 'Rupees (5)': 'Blue Rupee', 'Rupees (20)': 'Red Rupee',
    'Rupees (50)': 'Purple Rupee', 'Rupees (200)': 'Gold Rupee', 'Kokiri Sword': 'Kokiri Sword',
    'Deku Shield': 'Deku Shield', 'Hylian Shield': 'Hylian Shield', 'Mirror Shield': 'Mirror Shield',
    'Boomerang': 'Boomerang', 'Megaton Hammer': 'Megaton Hammer', 'Iron Boots': 'Iron Boots',
    'Hover Boots': 'Hover Boots', 'Lens of Truth': 'Lens of Truth',
    'Bomb Bag': 'Bomb Bag', 'Bow': 'Bow / Quiver', 'Slingshot': 'Slingshot / Bullet Bag',
    'Progressive Hookshot': 'Hookshot', 'Progressive Strength Upgrade': 'Strength Upgrade',
    'Progressive Scale': 'Scale', 'Progressive Wallet': 'Wallet', 'Magic Meter': 'Magic',
    'Ocarina': 'Ocarina', 'Bottle': 'Bottle', 'Bottle with Milk': 'Bottle with Milk',
    'Heart Container': 'Heart Container', 'Piece of Heart': 'Piece of Heart',
    'Gold Skulltula Token': 'Gold Skulltula Token', 'Recovery Heart': 'Recovery Heart',
    'Dins Fire': 'Din\'s Fire', 'Farores Wind': 'Farore\'s Wind', 'Nayrus Love': 'Nayru\'s Love',
    'Light Arrows': 'Light Arrows', 'Ice Arrows': 'Ice Arrows',
    'Zeldas Letter': 'Zelda\'s Letter', 'Biggoron Sword': 'Biggoron\'s Sword', 'Master Sword': 'Master Sword',
    'Fire Arrows': 'Fire Arrows', 'Stone of Agony': 'Stone of Agony',
    'Double Defense': 'Double Defense', 'Magic Jar': 'Large Magic Jar', 'Small Magic Jar': 'Small Magic Jar',
    'Nothing': 'Nothing',
    'Deku Stick Capacity': 'Deku Stick Capacity', 'Deku Nut Capacity': 'Deku Nut Capacity',
    'Deku Stick (1)': 'Deku Stick', 'Deku Nuts (5)': 'Deku Nuts (5)', 'Deku Nuts (10)': 'Deku Nuts (10)',
    'Deku Seeds (30)': 'Deku Seeds (30)', 'Bombs (5)': 'Bombs (5)', 'Bombs (10)': 'Bombs (10)',
    'Bombs (20)': 'Bombs (20)', 'Bombchus (5)': 'Bombchus (5)',
    'Bombchus (10)': 'Bombchus (10)', 'Bombchus (20)': 'Bombchus (20)',
    'Arrows (5)': 'Arrows (5)', 'Arrows (10)': 'Arrows (10)', 'Arrows (30)': 'Arrows (30)',
    'Scrub Seed': 'Business Scrub Seed', 'Gerudo Membership Card': 'Gerudo Membership Card',
    'Kokiri Emerald': 'Kokiri Emerald', 'Goron Ruby': 'Goron Ruby', 'Zora Sapphire': 'Zora Sapphire',
    'Forest Medallion': 'Forest Medallion', 'Fire Medallion': 'Fire Medallion',
    'Water Medallion': 'Water Medallion', 'Spirit Medallion': 'Spirit Medallion',
    'Shadow Medallion': 'Shadow Medallion', 'Light Medallion': 'Light Medallion',
    'Rutos Letter': 'Ruto\'s Letter', 'Weird Egg': 'Weird Egg', 'Claim Check': 'Claim Check',
    'Goron Tunic': 'Goron Tunic', 'Zora Tunic': 'Zora Tunic', 'Fairy Ocarina': 'Fairy Ocarina',
    'Ocarina of Time': 'Ocarina of Time',
}


DUNGEON_ITEM_KINDS = {'Small Key Ring': 'Key Ring', 'Small Key': 'Small Key', 'Boss Key': 'Boss Key', 'Map': 'Map', 'Compass': 'Compass'}
DUNGEON_LABELS = {
    'Deku Tree': 'Deku Tree', 'Dodongos Cavern': 'Dodongo\'s Cavern', 'Jabu Jabus Belly': 'Jabu-Jabu\'s Belly',
    'Forest Temple': 'Forest Temple', 'Fire Temple': 'Fire Temple', 'Water Temple': 'Water Temple',
    'Shadow Temple': 'Shadow Temple', 'Spirit Temple': 'Spirit Temple',
    'Bottom of the Well': 'Bottom of the Well', 'Ice Cavern': 'Ice Cavern',
    'Gerudo Training Ground': 'Gerudo Training Ground', 'Ganons Castle': 'Ganon\'s Castle',
    'Thieves Hideout': 'Thieves\' Hideout',
}


def reward_label(item, actor=''):
    if item.startswith('Soul ('):
        return soul_label(item)
    # A shelf left in place sells its own pack, which the logic item only approximates
    # ('Buy Bombchu (20)' stands for the remake's 30-pack): name the real one.
    from oot_rando.game.extra_sources import shop_ware_label
    ware = shop_ware_label(actor)
    if ware:
        return ware
    canonical = actor.removeprefix('Obj_Rando_').removeprefix('Obj_RandoWater_').removeprefix('Shop_Rando_')
    tiers = {'Item_Hookshot': 'Hookshot', 'Item_Longshot': 'Longshot',
             'Item_Gauntlet_Goron': 'Goron\'s Bracelet', 'Item_Gauntlet_Silver': 'Silver Gauntlets',
             'Item_Gauntlet_Gold': 'Golden Gauntlets', 'Item_Range_Bow': 'Fairy Bow',
             'Item_Quiver_Medium': 'Big Quiver', 'Item_Quiver_Large': 'Biggest Quiver',
             'Item_BombBag_Small': 'Bomb Bag', 'Item_BombBag_Medium': 'Big Bomb Bag',
             'Item_BombBag_Large': 'Biggest Bomb Bag',
             'Item_Ocarina_Fairy': 'Fairy Ocarina', 'Item_Ocarina_Time': 'Ocarina of Time',
             'Item_FairyBless_MPDouble': 'Double Magic', 'Item_Scale_Silver': 'Silver Scale',
             'Item_Scale_Gold': 'Golden Scale'}
    if canonical in tiers:
        return tiers[canonical]
    for kind, label in DUNGEON_ITEM_KINDS.items():
        if item.startswith(kind + ' (') and item.endswith(')'):
            dungeon = item[len(kind) + 2:-1]
            return label + ' — ' + DUNGEON_LABELS.get(dungeon, dungeon)
    plain = item.removeprefix('Remake: ')
    return ITEM_LABELS.get(item, ITEM_LABELS.get(plain, plain))


def build_tracking(seed_id, checks, full, read_raw):
    """Read only known, saved schema keys; never guess a collection from inventory."""
    schema = Byml(read_raw(GAMEDATA)).root['Data']
    keys = {typ: {int(e['Hash']) for e in entries
                  if e.get('SaveFileIndex') == 0 and 'Hash' in e}
            for typ, entries in schema.items()}
    placements = {p['id']: p for p in (full or {}).get('placements', [])}
    matches = (full or {}).get('matches', {})
    rows = {}
    for check in checks:
        gid = check['id']
        entry, placement = matches.get(gid, {}), placements.get(gid, {})
        ident = entry.get('hash') or (gid.rsplit('#', 1)[-1] if '#' in gid else gid)
        if check.get('spot_id'):            # a Gold Skulltula left in place: its actor's flag
            ident = check['spot_id'].rsplit('#', 1)[-1]
        collection = None
        if str(ident).isdigit() and int(ident) in keys.get('Bool64bitKey', set()):
            if not check.get('repeatable'):
                collection = {'type': 'bool64', 'hash': str(ident)}
        if entry.get('tracking_flag'):
            collection = {'type': 'bool', 'hash': str(murmur3(entry['tracking_flag']))}
        item = placement.get('item', entry.get('vanilla', ''))
        actor = placement.get('reward_actor', placement.get('after', entry.get('before', '')))
        rows[gid] = {'collection': collection, 'reward': reward_label(item, actor) if item else '',
                     'item': item, 'actor': actor, 'logic': check.get('logic', 'unknown'),
                     'location': 'Remake|' + gid if entry else None}
    inventory = []
    actors = dict(ACTOR_ITEMS)
    actors.update({actor: item for actor, item in TRADE_ACTORS.items() if actor not in actors})
    for item in (full or {}).get('souls', {}).get('items', []):
        actors[soul_actor(item)] = item
    options = (full or {}).get('options') or {}
    forging_components = ()
    forging_recipes = ()
    if options.get('multi_piece_forging'):
        from oot_rando.catalog import forging
        forging_components = forging.active_components(options)
        forging_recipes = forging.active_recipes(options)
        for comp in forging_components:
            actors[comp.actor] = comp.name

    def pouch_actor(actor):
        """Follow real PouchContent inheritance, including shared component resources."""
        try:
            pack = sarc(read_raw(f'Pack/Actor/{actor}.pack.zs'))
            components = resolve_components(pack, actor, byml_codec)
            ref = components.get('PouchContentRef')
            merged, seen = {}, set()
            while ref:
                path = pack_path(ref)
                if not path or path in seen:
                    break
                seen.add(path)
                document = Byml(pack[path] if path in pack else read_raw(path)).root
                merged = dict(document, **merged)
                ref = document.get('$parent')
            ref = merged.get('PouchActor', '')
            return PurePosixPath(ref).name.split('.')[0] if ref else actor
        except (KeyError, ValueError, FileNotFoundError):
            return actor

    counted = {'Gold Skulltula Token', 'Heart Container', 'Piece of Heart'}
    for actor, item in sorted(actors.items()):
        if item.startswith(('Rupee', 'Remake:')) or item in counted or item == 'Recovery Heart':
            continue
        if actor in ACTOR_ITEMS and actor not in TRADE_ACTORS:
            canonical = pouch_actor(actor)
        else:                                   # TRADE_ACTORS: some names are guesses, so a
            try:                                # missing actor must never stop the seed
                canonical = pouch_actor(actor)
            except Exception:                   # noqa: BLE001
                canonical = actor
        aliases = {
            'Item_Sword_Kokiri': ['Weapon_Sword_Kokiri'],
            'Item_Sword_Biggoron': ['Weapon_Sword_Biggoron'],
            'TBox_Shield_Deku': ['Weapon_Shield_Deku'], 'TBox_Shield_Hylian': ['Weapon_Shield_Hylian'],
            'Item_Shield_Mirror': ['Weapon_Shield_Mirror'],
            'Item_Range_Bow': ['Weapon_Range_Bow'],
            # The seed bag is given at the start: it no longer proves the slingshot.
            'Item_Range_SlingShot': ['Weapon_Range_SlingShot'],
            'Item_HeavyBoot': ['Armor_Adult_HeavyBoot'], 'Item_HoverBoot': ['Armor_Adult_HoverBoot'],
            # Worn items: the save names them as armour (found with tools/find_flags.py, 2026-11-29).
            'Item_Gauntlet_Goron': ['Armor_Child_Gauntlet_Goron'],
            'Item_Gauntlet_Silver': ['Armor_Adult_Gauntlet_Silver'],
            'Item_Gauntlet_Gold': ['Armor_Adult_Gauntlet_Gold'],
            'Obj_Armor_Goron': ['Armor_Adult_Goron'], 'Obj_Armor_Zora': ['Armor_Adult_Zora'],
            # The save's flag is Armor_GlassTruth (found with tools/find_flags.py, 2026-11-29).
            'Item_GlassTruth': ['Armor_GlassTruth', 'Armor_Child_GlassTruth', 'Armor_Adult_GlassTruth'],
            'Item_Arrow_Fire': ['Item_Held_Fire'],
            'Item_Arrow_Ice': ['Item_Held_Ice'],
            'Item_Arrow_Light': ['Item_Held_Light'],
        }
        level = PROGRESSIVE[item].index(actor) + 1 if actor in PROGRESSIVE.get(item, []) else 1
        own = [] if actor in ACTOR_ITEMS else [actor]     # TRADE_ACTORS: the flag bears its name
        for candidate in set([canonical] + aliases.get(actor, []) + own):
            key = murmur3('IsGet.' + candidate)
            if key in keys.get('Bool', set()):
                inventory.append({'item': item, 'hash': str(key), 'count': level})
        for elem_actor, held_flag in (
            ('Item_Arrow_Fire', 'RandoHeldArrow.Fire'),
            ('Item_Arrow_Ice', 'RandoHeldArrow.Ice'),
            ('Item_Arrow_Light', 'RandoHeldArrow.Light'),
        ):
            if actor == elem_actor:
                hkey = murmur3(held_flag)
                if hkey in keys.get('Bool', set()):
                    inventory.append({'item': item, 'hash': str(hkey), 'count': 1})
    if options.get('multi_piece_forging'):
        for recipe in forging_recipes:
            flag_name = f'RandoCraft.{recipe.id}'
            ckey = murmur3(flag_name)
            if ckey in keys.get('Bool', set()):
                inventory.append({'item': flag_name, 'hash': str(ckey), 'count': 1})
        if options.get('forging_membership_card', True):
            cc_key = murmur3('IsGet.Item_ClaimCheck')
            if cc_key in keys.get('Bool', set()):
                inventory.append({'item': 'Biggoron Membership Card', 'hash': str(cc_key), 'count': 1})
    # Zones (map folders) where the enemies of each soul appear, for the tracker.
    families = (full or {}).get('souls', {}).get('families', {})
    souls = [{'item': soul_item(key), 'zones': list(folders)} for key, folders in sorted(families.items())]
    # Dungeon keys (small keys found / total, boss key), read from DungeonInfo.<folder>.
    dungeon_keys = key_tracking(full.get('options'), keys) if full else []
    counters = [{'item': item, 'hash': str(murmur3(name))} for item, name in COUNTERS.items()
                if murmur3(name) in keys.get('Int', set())]
    for comp in forging_components:
        stock_hash = murmur3(f'PouchData.{comp.actor}.StockNum')
        if stock_hash in keys.get('Int', set()):
            counters.append({'item': comp.name, 'hash': str(stock_hash)})
    return {'schema_version': 1, 'seed_id': seed_id, 'checks': rows, 'inventory': inventory, 'souls': souls,
            'keys': dungeon_keys, 'counters': counters,
            'logic': (full or {}).get('tracking_logic'),
            'event_markers': (full or {}).get('collection_markers', {}),
            'repeatables': (full or {}).get('repeatables', []),
            'skulltula_sources': (full or {}).get('skulltula_sources', []),
            'logic_world_sha256': (full or {}).get('logic_world_sha256'),
            'known_bool64': [str(h) for h in sorted(keys.get('Bool64bitKey', set()))]}


def key_tracking(options, saved_keys):
    """Tracker rows of the dungeon keys: GameData hashes to read, per dungeon.

    ``saved_keys``: {'Int': hashes, 'Bool': hashes} of the saved GameData entries.
    Small keys found = max(``SmallKeyTotalNum``, ``SmallKeyNum`` held), or every key
    once the key ring is applied (``RandoKeyRing.<folder>``) or with keys "Removed".
    """
    options = options or {}
    removed_small = options.get('shuffle_smallkeys') == 'remove'
    removed_boss = options.get('shuffle_bosskeys') == 'remove'
    rows = []
    for folder in dict.fromkeys(list(RING_DUNGEONS) + list(TRACKED_BOSS_KEYS)):
        base = f'DungeonInfo.{folder}.'
        row = {'folder': folder, 'dungeon': ZONE_LABELS.get(folder, folder), 'small': None, 'boss': None}
        if folder in RING_DUNGEONS:
            found, held = murmur3(base + 'SmallKeyTotalNum'), murmur3(base + 'SmallKeyNum')
            if {found, held} <= saved_keys.get('Int', set()):
                ring = murmur3(APPLIED_PREFIX + folder)
                row['small'] = {'total': RING_DUNGEONS[folder], 'found': str(found), 'held': str(held),
                                'ring': str(ring) if ring in saved_keys.get('Bool', set()) else None,
                                'all': removed_small}
        if folder in TRACKED_BOSS_KEYS:
            boss = murmur3(base + 'IsGetBossKey')
            if boss in saved_keys.get('Bool', set()):
                row['boss'] = {'hash': str(boss), 'all': removed_boss and folder in BOSS_KEY_DUNGEONS}
        if row['small'] or row['boss']:
            rows.append(row)
    return rows
