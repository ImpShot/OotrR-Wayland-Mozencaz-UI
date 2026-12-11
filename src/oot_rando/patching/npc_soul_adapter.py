"""NPC Souls (``shuffle_npc_souls``) and Languages (``shuffle_languages``) for the remake.

Both features reuse ``patching/soul_adapter.py``'s proven ``Item_Soul_*`` key-item
and ``IsGet.*`` flag pipeline:

* **NPC Souls** gate ``Npc_*`` Banc actors via ``Presence`` (and ``BoolExp`` ANDs
  when an NPC already has a vanilla ``Presence``), exactly like Enemy Souls.
  Modes: ``off``, ``regional``, ``named``, ``all``.
* **Languages** add progression items (``Hylian``, ``Gerudo``, ``Zora``, ``Goron``,
  and optionally ``Kokiri``) and check them at the native NPC talk entry points so
  NPCs still appear in the world but speak gibberish from
  ``EventFlowMsg/Npc_Common_Msg.msbt`` until you learn their language.
"""
import copy
from collections import defaultdict

from oot_rando.catalog.souls import (
    FLAG_PREFIX,
    LANGUAGES,
    soul_actor,
    soul_item,
)

COMMON_MSG_FILE = 'EventFlowMsg/Npc_Common_Msg.msbt'

# Story/cutscene/blocker proxies that must never be hidden or talk-blocked.
NPC_EXCLUDED_PREFIXES = (
    'Npc_Invisible_',
    'Npc_Dream',
    'Npc_Dummy',
    'Npc_JabuJabu',
    'Npc_DekuTreeChild',
    'Npc_Kaepora',
    'Npc_GuidePoe',
    'Npc_Hylia_Zelda_Adult',
    'Npc_Pierre',
    'Npc_Bonooru',
)
# Blocker NPCs kept visible under NPC Souls so closed-forest / SFM gates stay intact,
# while still speaking gibberish under Languages (with Showed Mido Sword & Shield gated).
NPC_SOUL_EXCLUDED_PREFIXES = ('Npc_Kokiri_Mido',)
# Lon Lon Ranch corral horses hidden alongside ranch NPCs when NPC Souls are active.
# Cows (Animal_Cow*) and Epona (Animal_Epona_*) are intentionally NEVER included.
LLR_HORSE_FAMILIES = {
    'Animal_Horse': 'Malon',
    'Animal_Horse_Archery': 'Malon',
    'Animal_Horse_For_Ingo': 'Ingo',
}
NPC_EXCLUDED_FOLDERS = frozenset(('DreamWorld', 'GanonCastle', 'InsideGanonCastle'))
# Dm_Kokiri_0045 binds this existing actor as part of opening Link's front door.
# Keep that cast member; her separate reward and proximity triggers are gated.
INTRO_SARIA_MAP = 'Banc/KokiriForest/KokiriForest_Child_Static.bcett.byml.zs'
INTRO_SARIA_HASH = '16097077748091123349'
# Ocarina points start a reward or minigame without interacting with the NPC.
NPC_REWARD_PROXIES = {
    ('Banc/GoronCity/GoronCity_Child_Dynamic.bcett.byml.zs',
     '4860297480044542359', 'OcarinaPoint_GoronCity_SariaSong'): 'Darunia',
    ('Banc/LostWood/LostWood_Child_Static.bcett.byml.zs',
     '15112038347036838307', 'OcarinaPoint_SkullKidSession'): 'SkullKid',
    ('Banc/LostWood/LostWood_Child_Static.bcett.byml.zs',
     '15642209195443265682', 'OcarinaPoint_SkullKidEvent'): 'SkullKid',
}
# These two regional souls are needed even without a visible actor in their
# Banc: the native sensor creates/binds the encounter when the scene starts.
PROXIMITY_ONLY_REGIONS = ('DeathMountainCrater', 'DesertColossus')

# (npc_family_id, Gyaml prefixes) — matched most-specific first.
NPC_NAMED_PREFIXES = (
    ('Saria', ('Npc_Kokiri_Saria',)),
    ('Malon', ('Npc_Hylia_Malon',)),
    ('Talon', ('Npc_Hylia_Talon',)),
    ('Ingo', ('Npc_Hylia_Ingo',)),
    ('Zelda', ('Npc_Hylia_Zelda_Child',)),
    ('Impa', ('Npc_Hylia_Impa',)),
    ('Sheik', ('Npc_Hylia_Sheik',)),
    ('DaruniaJr', ('Npc_Goron_DaruniaJr',)),
    ('Darunia', ('Npc_Goron_Darunia_Adult', 'Npc_Goron_Darunia_Child')),
    ('Biggoron', ('Npc_Goron_Biggoron',)),
    ('Medigoron', ('Npc_Goron_Medigoron',)),
    ('KingZora', ('Npc_Zora_KingZora',)),
    ('Ruto', ('Npc_Zora_Ruto',)),
    ('Dampe', ('Npc_Hylia_Dampe',)),
    ('Anju', ('Npc_Hylia_049',)),
    ('PoeCollector', ('Npc_Hylia_046_BottleShop', 'Npc_Hylia_048_BottleShop')),
    ('Skulltula', ('Npc_SkullDad', 'Npc_SkullChild')),
    ('SkullKid', ('Npc_SkullKid',)),
    ('Fishman', ('Npc_Hylia_Fishman',)),
    ('RunningMan', ('Npc_Hylia_RunningMan',)),
    ('Nabooru', ('Npc_Gerudo_Nabooru',)),
)

TRIBE_FOLK = {
    'Npc_Kokiri_': 'KokiriFolk',
    'Npc_Hylia_': 'HylianFolk',
    'Npc_Goron_': 'GoronFolk',
    'Npc_Zora_': 'ZoraFolk',
    'Npc_Gerudo_': 'GerudoFolk',
}
FOLK_IDS = frozenset(TRIBE_FOLK.values())

TRIBE_FLOW_PREFIX = {
    'Hylian': ('Npc_Hylia_', 'Npc_SkullDad', 'Npc_SkullChild_'),
    'Gerudo': ('Npc_Gerudo_',),
    'Zora': ('Npc_Zora_',),
    'Goron': ('Npc_Goron_',),
    'Kokiri': ('Npc_Kokiri_',),
}

# Only ordinary player-initiated conversations. Forced interruptions, proximity
# balloons, doors and story scenes have their own EventSetting rows and must not
# lose their movement, flag writes or camera cleanup when a language is missing.
TALK_COMPONENTS = frozenset((
    'NPCTalk', 'NPCTalkNoPause', 'NPCGatherTalkNoPause', 'NPCChaseTalkNoPause',
    'NPCTalkForDiggingHoleTour', 'ObstacleHideEvent',
))

# The two Hylian minigame hosts also have interactions registered under the
# minigame's flow rather than the NPC's own. Do not gate exits and give-up paths.
HYLIAN_MINIGAME_TALKS = {
    'MiniGame_Fishing': frozenset(('Step01_Child_Talk', 'Step01_Adult_Talk', 'Ready_Child_Talk', 'Ready_Adult_Talk')),
    'MiniGame_HitTarget': frozenset(('Ready_Npc_Hylia_019_Shop_Child_Talk', 'Ready_Child_Talk', 'Ready_Adult_Talk')),
}

# Native Npc_Gerudo_006 opens the Wasteland gate; Npc_Gerudo_004 opens GTG.
# Ingo starts the ranch race; Mido clears the closed Deku Tree blocker.
LANGUAGE_EVENT_GATES = {
    'GF Gate Open': 'Gerudo',
    'Epona': 'Hylian',
    'Links Cow': 'Hylian',
    'Showed Mido Sword & Shield': 'Kokiri',
}
LANGUAGE_EXIT_GATES = {
    ('Gerudo Fortress', 'Gerudo Training Ground Lobby'): 'Gerudo',
    ('Jabu Jabus Belly Main', 'Jabu Jabus Belly Depths'): 'Zora',
    ('Jabu Jabus Belly Main', 'Jabu Jabus Belly Before Boss'): 'Zora',
}

# Region exit -> (npc_family_id, map_folder)
NPC_EXIT_GATES = {
    ('Gerudo Fortress', 'Gerudo Training Ground Lobby'): ('GerudoFolk', 'GerudoFortress'),
    ('Jabu Jabus Belly Main', 'Jabu Jabus Belly Depths'): ('Ruto', 'InsideJabuJabuBelly'),
    ('Jabu Jabus Belly Main', 'Jabu Jabus Belly Before Boss'): ('Ruto', 'InsideJabuJabuBelly'),
}

# AP location -> (npc_family_id, language_tribe_or_None, map_folder)
NPC_LOCATION_GATES = {
    'LW Gift from Saria': ('Saria', 'Kokiri', 'KokiriForest'),
    'Song from Saria': ('Saria', 'Kokiri', 'SacredForestMeadow'),
    'HC Malon Egg': ('Malon', 'Hylian', 'HyruleCastle'),
    'Song from Malon': ('Malon', 'Hylian', 'HyruleField'),
    'LLR Talons Chickens': ('Talon', 'Hylian', 'HyruleField'),
    'HC Zeldas Letter': ('Zelda', 'Hylian', 'HyruleCastle'),
    'Song from Impa': ('Impa', 'Hylian', 'HyruleCastle'),
    'Sheik in Forest': ('Sheik', 'Hylian', 'SacredForestMeadow'),
    'Sheik in Crater': ('Sheik', 'Hylian', 'DeathMountainCrater'),
    'Sheik in Ice Cavern': ('Sheik', 'Hylian', 'IceCavern'),
    'Sheik in Kakariko': ('Sheik', 'Hylian', 'KakarikoVillage'),
    'Sheik at Colossus': ('Sheik', 'Hylian', 'DesertColossus'),
    'Sheik at Temple': ('Sheik', 'Hylian', 'Market'),
    'GC Darunias Joy': ('Darunia', 'Goron', 'GoronCity'),
    'GC Rolling Goron as Adult': ('DaruniaJr', 'Goron', 'GoronCity'),
    'GC Rolling Goron as Child': ('GoronFolk', 'Goron', 'GoronCity'),
    'DMT Biggoron': ('Biggoron', 'Goron', 'DeathMountainTrail'),
    'GC Medigoron': ('Medigoron', 'Goron', 'GoronCity'),
    'ZD King Zora Thawed': ('KingZora', 'Zora', 'ZoraDomain'),
    'Deliver Rutos Letter': ('KingZora', 'Zora', 'ZoraDomain'),
    'ZD Diving Minigame': ('ZoraFolk', 'Zora', 'ZoraDomain'),
    'Graveyard Dampe Gravedigging Tour': ('Dampe', 'Hylian', 'Graveyard'),
    'Graveyard Dampe Race Hookshot Chest': ('Dampe', 'Hylian', 'Graveyard'),
    'Graveyard Dampe Race Freestanding PoH': ('Dampe', 'Hylian', 'Graveyard'),
    'Kak Anju as Child': ('Anju', 'Hylian', 'KakarikoVillage'),
    'Kak Anju as Adult': ('Anju', 'Hylian', 'KakarikoVillage'),
    'Market 10 Big Poes': ('PoeCollector', 'Hylian', 'Market'),
    'Kak 10 Gold Skulltula Reward': ('Skulltula', 'Hylian', 'KakarikoVillage'),
    'Kak 20 Gold Skulltula Reward': ('Skulltula', 'Hylian', 'KakarikoVillage'),
    'Kak 30 Gold Skulltula Reward': ('Skulltula', 'Hylian', 'KakarikoVillage'),
    'Kak 40 Gold Skulltula Reward': ('Skulltula', 'Hylian', 'KakarikoVillage'),
    'Kak 50 Gold Skulltula Reward': ('Skulltula', 'Hylian', 'KakarikoVillage'),
    'LW Skull Kid': ('SkullKid', None, 'LostWood'),
    'LW Ocarina Memory Game': ('SkullKid', None, 'LostWood'),
    'LH Child Fishing': ('Fishman', 'Hylian', 'LakeHylia'),
    'LH Adult Fishing': ('Fishman', 'Hylian', 'LakeHylia'),
    'Market Lost Dog': ('HylianFolk', 'Hylian', 'Market'),
    'Market Bombchu Bowling First Prize': ('HylianFolk', 'Hylian', 'Market'),
    'Market Bombchu Bowling Second Prize': ('HylianFolk', 'Hylian', 'Market'),
    'Market Shooting Gallery Reward': ('HylianFolk', 'Hylian', 'Market'),
    'Market Treasure Chest Game Reward': ('HylianFolk', 'Hylian', 'Market'),
    'Kak Man on Roof': ('HylianFolk', 'Hylian', 'KakarikoVillage'),
    'Kak Shooting Gallery Reward': ('HylianFolk', 'Hylian', 'KakarikoVillage'),
    'Song from Windmill': ('HylianFolk', 'Hylian', 'KakarikoVillage'),
    'LH Lab Dive': ('HylianFolk', 'Hylian', 'LakeHylia'),
    'GF HBA 1000 Points': ('GerudoFolk', 'Gerudo', 'GerudoFortress'),
    'GF HBA 1500 Points': ('GerudoFolk', 'Gerudo', 'GerudoFortress'),
    'GF Gate Open': ('GerudoFolk', 'Gerudo', 'GerudoFortress'),
    'Epona': ('Ingo', 'Hylian', 'HyruleField'),
    'Links Cow': ('Malon', 'Hylian', 'HyruleField'),
    'Jabu Jabus Belly Boomerang Chest': ('Ruto', 'Zora', 'InsideJabuJabuBelly'),
    'Skull Mask': ('MaskSalesman', 'Hylian', 'Market'),
    'Mask of Truth': ('MaskSalesman', 'Hylian', 'Market'),
    'Market Big Poes 1st Reward': ('PoeCollector', 'Hylian', 'Market'),
    'Market Potion Shop Bottle': ('Shopkeepers', 'Hylian', 'Market'),
    # Shuffled adult trade sequence intermediate rewards (adult_trade='shuffle')
    'Kak Anju Trade Pocket Cucco': ('Anju', 'Hylian', 'KakarikoVillage'),
    'LW Grog Trade Cojiro': ('HylianFolk', 'Hylian', 'LostWood'),
    'Kak Granny Trade Odd Mushroom': ('HylianFolk', 'Hylian', 'KakarikoVillage'),
    'LW Fado Trade Odd Potion': ('KokiriFolk', 'Kokiri', 'LostWood'),
    'GV Carpenter Trade Poachers Saw': ('HylianFolk', 'Hylian', 'GerudoValley'),
    'DMT Biggoron Trade Broken Sword': ('Biggoron', 'Goron', 'DeathMountainTrail'),
    'ZD King Zora Trade Prescription': ('KingZora', 'Zora', 'ZoraDomain'),
    'LH Scientist Trade Eyeball Frog': ('HylianFolk', 'Hylian', 'LakeHylia'),
    'DMT Biggoron Trade Eyedrops': ('Biggoron', 'Goron', 'DeathMountainTrail'),
    # Shop checks require Shopkeepers NPC Soul (when NPC Souls active) and the local
    # shopkeeper's Tribal Language (when Languages active).
    **{f'KF Shop Item {i}': ('Shopkeepers', 'Kokiri', 'KokiriForest') for i in range(1, 9)},
    **{f'Market Bazaar Item {i}': ('Shopkeepers', 'Hylian', 'Market') for i in range(1, 9)},
    **{f'Market Potion Shop Item {i}': ('Shopkeepers', 'Hylian', 'Market') for i in range(1, 9)},
    **{f'Market Bombchu Shop Item {i}': ('Shopkeepers', 'Hylian', 'Market') for i in range(1, 9)},
    **{f'Kak Bazaar Item {i}': ('Shopkeepers', 'Hylian', 'KakarikoVillage') for i in range(1, 9)},
    **{f'Kak Potion Shop Item {i}': ('Shopkeepers', 'Hylian', 'KakarikoVillage') for i in range(1, 9)},
    **{f'GC Shop Item {i}': ('Shopkeepers', 'Goron', 'GoronCity') for i in range(1, 9)},
    **{f'ZD Shop Item {i}': ('Shopkeepers', 'Zora', 'ZoraDomain') for i in range(1, 9)},
}

GIBBERISH_TEXTS = {
    'Hylian': (
        "Hyr-vosh... talen-dor? ...?\n(Vous ne comprenez pas encore l'hylien !)",
        "Hyr-vosh... talen-dor? ...?\n(You don't understand Hylian yet!)",
    ),
    'Gerudo': (
        "Sav'aaq... vaba-kesh! ...?\n(Vous ne comprenez pas encore le gerudo !)",
        "Sav'aaq... vaba-kesh! ...?\n(You don't understand Gerudo yet!)",
    ),
    'Zora': (
        "Blub-zrrt... kora-plish? ...?\n(Vous ne comprenez pas encore le zora !)",
        "Blub-zrrt... kora-plish? ...?\n(You don't understand Zora yet!)",
    ),
    'Goron': (
        "Goro-krrk... boro-goro! ...?\n(Vous ne comprenez pas encore le goron !)",
        "Goro-krrk... boro-goro! ...?\n(You don't understand Goron yet!)",
    ),
    'Kokiri': (
        "Fay-liri... koku-tiri? ...?\n(Vous ne comprenez pas encore le kokiri !)",
        "Fay-liri... koku-tiri? ...?\n(You don't understand Kokiri yet!)",
    ),
}


def npc_excluded(actor, folder):
    if folder in NPC_EXCLUDED_FOLDERS:
        return True
    return any(actor.startswith(prefix) for prefix in NPC_EXCLUDED_PREFIXES + NPC_SOUL_EXCLUDED_PREFIXES)


def npc_family_of(actor, include_folk=False):
    """Map an ``Npc_*`` (or shop shelf ``Shop_*``) Gyaml to its NPC Soul family id, or ``None``."""
    if actor.startswith('Shop_') and not actor.startswith('Shop_Board_'):
        return 'MaskSalesman' if actor.startswith('Shop_Mask_') else 'Shopkeepers'
    if not actor.startswith('Npc_'):
        return None
    if actor.startswith('Npc_Hylia_023'):
        return 'MaskSalesman'
    if actor.startswith(('Npc_Hylia_019', 'Npc_Hylia_022', 'Npc_Hylia_067')):
        return 'HylianFolk' if include_folk else None
    if '_Shop' in actor:
        return 'Shopkeepers'
    for family, prefixes in NPC_NAMED_PREFIXES:
        for prefix in prefixes:
            if actor == prefix or actor.startswith(prefix + '_') or actor.startswith(prefix):
                return family
    if include_folk:
        for prefix, folk in TRIBE_FOLK.items():
            if actor.startswith(prefix):
                return folk
    return None


def scan_npcs(maps):
    """Extract all ``Npc_*`` actor records from already-loaded Banc ``maps``."""
    npcs = []
    for resource, doc in sorted(maps.items()):
        parts = resource.split('/')
        folder = parts[1] if len(parts) >= 3 and parts[0] == 'Banc' else ''
        root = doc.get('root', doc) if isinstance(doc, dict) else {}
        for index, actor in enumerate(root.get('Actors', ())):
            gyaml = actor.get('Gyaml', '')
            actor_hash = str(actor.get('Hash'))
            is_proxy = (resource, actor_hash, gyaml) in NPC_REWARD_PROXIES
            is_llr_horse = folder == 'HyruleField' and gyaml in LLR_HORSE_FAMILIES
            is_shop_shelf = (
                gyaml.startswith('Shop_')
                and not gyaml.startswith('Shop_Board_')
                and folder not in NPC_EXCLUDED_FOLDERS
            )
            if (not is_proxy and not is_llr_horse and not is_shop_shelf
                    and (not gyaml.startswith('Npc_') or npc_excluded(gyaml, folder))):
                continue
            presence = copy.deepcopy(actor.get('Presence'))
            npcs.append({
                'resource': resource,
                'index': index,
                'folder': folder,
                'actor': gyaml,
                'hash': actor_hash,
                'presence': presence,
            })
    return npcs


def plan_npc_souls(mode, npcs, *, skip_child_zelda=False, skip_intro_saria=False):
    """Plan NPC Soul items, Banc Presence edits, and location requirements."""
    from oot_rando.patching import child_castle_skip

    empty = {'mode': mode, 'items': [], 'edits': [], 'location_requirements': {}, 'exit_requirements': {}}
    if mode not in ('regional', 'named', 'all') or not npcs:
        return empty
    edits = []
    keys = {'NPC:Region:' + folder for folder in PROXIMITY_ONLY_REGIONS} if mode == 'regional' else set()
    for npc in npcs:
        if not skip_intro_saria and npc['resource'] == INTRO_SARIA_MAP and npc['hash'] == INTRO_SARIA_HASH:
            continue
        # Sleeping Castle Talon at the milk crates is a blocker NPC (like Mido):
        # when skip_child_zelda=True, child_castle_skip hides him via Talon_AfterWakeUp;
        # when skip_child_zelda=False, he must stay asleep blocking the crate path until
        # woken with Weird Egg (hiding him under NPC Souls would let Link walk into HC
        # Garden without Weird Egg, and obtaining Talon's Soul later would re-block it!).
        # The separate ranch Talon stays gated on Talon's Soul as normal.
        if (npc['resource'] == child_castle_skip.CASTLE_TALON_MAP
                and npc['hash'] == str(child_castle_skip.CASTLE_TALON_HASH)):
            continue
        if mode == 'regional':
            key = 'NPC:Region:' + npc['folder']
        else:
            family = NPC_REWARD_PROXIES.get((npc['resource'], npc['hash'], npc['actor']))
            if family is None and npc['folder'] == 'HyruleField':
                family = LLR_HORSE_FAMILIES.get(npc['actor'])
            family = family or npc_family_of(npc['actor'], include_folk=(mode == 'all'))
            if family is None:
                continue
            key = 'NPC:' + family
        keys.add(key)
        item = soul_item(key)
        edit = {
            'resource': npc['resource'],
            'index': npc['index'],
            'actor': npc['actor'],
            'hash': npc['hash'],
            'soul': key,
            'flag': FLAG_PREFIX + soul_actor(item),
            'vanilla': npc['presence'],
        }
        # Bombchu Shop opens from the start (story_fixes replaces Fire Stone quest with
        # Sequence_IsChildhood); compose the soul BoolExp against Sequence_IsChildhood
        # rather than re-locking the vendor behind Dodongo's Cavern.
        if (npc['actor'] == 'Npc_Hylia_021_Shop_Child'
                and isinstance(npc['presence'], dict)
                and npc['presence'].get('FlagName') == 'Get_StoneOfFire_IsCompleted_Exp'):
            eff = copy.deepcopy(npc['presence'])
            eff['FlagName'] = 'Sequence_IsChildhood'
            edit['effective_vanilla'] = eff
        edits.append(edit)
    items = sorted(soul_item(k) for k in keys)
    loc_req = {}
    for loc, (npc_id, _tribe, folder) in NPC_LOCATION_GATES.items():
        if mode == 'regional':
            key = 'NPC:Region:' + folder
        else:
            if npc_id in FOLK_IDS and mode != 'all':
                continue
            key = 'NPC:' + npc_id
        if key in keys:
            loc_req.setdefault(loc, set()).add(soul_item(key))
    exit_req = {}
    for edge, (npc_id, folder) in NPC_EXIT_GATES.items():
        if mode == 'regional':
            key = 'NPC:Region:' + folder
        else:
            if npc_id in FOLK_IDS and mode != 'all':
                continue
            key = 'NPC:' + npc_id
        if key in keys:
            exit_req.setdefault(edge, set()).add(soul_item(key))
    return {
        'mode': mode,
        'items': items,
        'edits': edits,
        'location_requirements': {k: sorted(v) for k, v in sorted(loc_req.items())},
        'exit_requirements': exit_req,
    }


def active_languages(mode):
    if mode == 'four':
        return ('Hylian', 'Gerudo', 'Zora', 'Goron')
    if mode == 'all':
        return LANGUAGES
    return ()


def plan_languages(mode):
    """Plan Language progression items and location requirements."""
    tribes = active_languages(mode)
    if not tribes:
        return {'mode': mode, 'tribes': [], 'items': [], 'location_requirements': {}, 'exit_requirements': {}}
    items = sorted(soul_item('Lang:' + t) for t in tribes)
    tribe_set = set(tribes)
    loc_req = {}
    for loc, (_npc_id, tribe, _folder) in NPC_LOCATION_GATES.items():
        if tribe in tribe_set:
            loc_req.setdefault(loc, set()).add(soul_item('Lang:' + tribe))
    for event, tribe in LANGUAGE_EVENT_GATES.items():
        if tribe in tribe_set:
            loc_req.setdefault(event, set()).add(soul_item('Lang:' + tribe))
    return {
        'mode': mode,
        'tribes': list(tribes),
        'items': items,
        'location_requirements': {k: sorted(v) for k, v in sorted(loc_req.items())},
        'exit_requirements': {edge: {soul_item('Lang:' + tribe)}
                              for edge, tribe in LANGUAGE_EXIT_GATES.items() if tribe in tribe_set},
    }


def language_message_label(tribe):
    return 'RandoLang_' + tribe


def patch_language_messages(raw_archive, language, tribes):
    """Add gibberish dialogue lines to ``EventFlowMsg/Npc_Common_Msg.msbt`` in one Mals archive."""
    from oot_rando.formats import byml_codec, msbt
    from oot_rando.formats.inspect_resources import sarc
    files = dict(sarc(raw_archive))
    if COMMON_MSG_FILE not in files:
        return raw_archive
    message = msbt.load(files[COMMON_MSG_FILE])
    is_fr = language.endswith('fr')
    for tribe in tribes:
        label = language_message_label(tribe)
        text = GIBBERISH_TEXTS[tribe][0 if is_fr else 1]
        if message.get(label) is None:
            message.add(label, text)
    files[COMMON_MSG_FILE] = msbt.dump(message)
    return byml_codec.build_sarc(files)


def flow_tribe_of(member_path):
    """Return the tribe for a flow with registered language-sensitive entries."""
    if not member_path.startswith('Event/EventFlow/') or not member_path.endswith('.bfevfl.zs'):
        return None
    stem = member_path.split('/')[-1].split('.')[0]
    if stem in HYLIAN_MINIGAME_TALKS:
        return 'Hylian'
    if any(stem.startswith(p) for p in NPC_EXCLUDED_PREFIXES):
        return None
    for tribe, prefixes in TRIBE_FLOW_PREFIX.items():
        if stem.startswith(prefixes):
            return tribe
    return None


def language_talk_entries(event_settings):
    """Native talk flow -> entry names, including quest-dependent and group talks."""
    entries = defaultdict(set)
    for row in event_settings:
        flow = (row.get('FlowchartFileName') or '').rsplit('/', 1)[-1]
        if not flow.endswith('.evfc'):
            continue
        path = 'Event/EventFlow/' + flow.removesuffix('.evfc') + '.bfevfl.zs'
        tribe = flow_tribe_of(path)
        if not tribe:
            continue
        component = (row.get('EventSettingComponentList') or '').rsplit('/', 1)[-1].split('.', 1)[0]
        entry = row.get('EntryPointName')
        if component not in TALK_COMPONENTS or not entry:
            continue
        extras = HYLIAN_MINIGAME_TALKS.get(flow.removesuffix('.evfc'))
        if extras is not None:
            if entry in extras:
                entries[path].add(entry)
        elif row.get('__RowId', '').startswith(TRIBE_FLOW_PREFIX[tribe]) and not entry.startswith('CheckRestrictedDoor'):
            entries[path].add(entry)
    return entries


def language_flow_targets(members, event_settings, tribes):
    """Map vanilla resources (including updated flow variants) to their talk entries."""
    entries = language_talk_entries(event_settings)
    targets = {}
    for path in sorted(members):
        tribe = flow_tribe_of(path)
        if tribe not in tribes:
            continue
        base = path.replace('.110.bfevfl.zs', '.bfevfl.zs')
        if base in entries:
            targets[path] = tribe, entries[base]
    return targets


LANGUAGE_STARTER_FLOW = 'Event/EventFlow/InitTalk.bfevfl.zs'


def language_starter_params(raw):
    from oot_rando.formats.evfl_tools import parse_flow

    chart = parse_flow(raw).flowchart
    return next(a.params.data for a in chart.actors if str(a.identifier) == 'Npc_EventStarter')


def language_flow_files(read_raw, members, event_settings, tribes):
    targets = language_flow_targets(members, event_settings, tribes)
    starter = language_starter_params(read_raw(LANGUAGE_STARTER_FLOW))
    return {path: patch_npc_talk_flow(read_raw(path), tribe, entries, starter)
            for path, (tribe, entries) in targets.items()}


def language_talk_wiring(raw, names):
    """Record the gate, its two continuations, and that gibberish ends the talk."""
    from evfl.event import ActionEvent, SwitchEvent
    from oot_rando.formats.evfl_tools import case_target, parse_flow

    wiring = {}
    for entry in parse_flow(raw).flowchart.entry_points:
        if entry.name not in names:
            continue
        gate = entry.main_event.v
        if gate is None or not isinstance(gate.data, SwitchEvent):
            continue
        yes, no = case_target(gate, 0), case_target(gate, 1)
        if yes is None or no is None or not isinstance(no.data, ActionEvent):
            continue
        wiring[entry.name] = (gate.name, str(gate.data.actor.v.identifier), gate.data.actor_query.v.v,
                              yes.name, no.name, str(no.data.actor.v.identifier), no.data.actor_action.v.v,
                              no.data.nxt.v.name if no.data.nxt.v else None)
    return wiring


def patch_npc_talk_flow(raw, tribe, entries, starter_params):
    """A locked talk shows only gibberish; learning the language restores the native flow."""
    from evfl.actor import Actor
    from evfl.common import ActorIdentifier
    from evfl.container import Container
    from evfl.util import make_index
    from oot_rando.patching.progressive import FlowEditor

    editor = FlowEditor(raw, 'NPC talk')
    talk_eps = [ep for ep in editor.chart.entry_points if ep.name in entries and ep.main_event.v is not None]
    if {ep.name for ep in talk_eps} != set(entries):
        raise ValueError(f'Native talk entries missing from {editor.chart.name}: '
                         f'{sorted(set(entries) - {ep.name for ep in talk_eps})}')

    # Npc_EventStarter is bound to the actual NPC that initiated this event.
    # Some conversations only invoke subflows and never declare a local speaker.
    speaker_name = 'Npc_EventStarter'
    speaker = next((a for a in editor.chart.actors if str(a.identifier) == speaker_name), None)
    if speaker is None:
        speaker = Actor()
        speaker.identifier = ActorIdentifier(speaker_name)
        speaker.concurrent_clips = 1
        editor.chart.actors.append(speaker)
    if speaker.params is None:
        speaker.params = Container()
        speaker.params.data = dict(starter_params)
    flag_name = FLAG_PREFIX + soul_actor(soul_item('Lang:' + tribe))
    msg_id = 'EventFlowMsg/Npc_Common_Msg:' + language_message_label(tribe)

    gibberish_params = {
        'ASName': '',
        'ChangeMstxtForActor': False,
        'ChoiceCancelNo': 0,
        'ChoiceDefaultNo': 0,
        'ChoiceLabel1': 0,
        'ChoiceLabel2': 0,
        'ChoiceLabel3': 0,
        'ChoiceLabel4': 0,
        'ChoiceNumber': 0,
        'EndDialogOption': 0,
        'IsAnimeDriven': False,
        'IsAnonymous': False,
        'IsCloseDialog': True,
        'IsNotBecomeSpeaker': False,
        'IsNotOpenIfSkipedMostRecent': False,
        'IsOverrideStyle': False,
        'IsPlayASAllSlot': False,
        'IsWaitEnd': True,
        'MaintainPerformanceState': 0,
        'MessageId': msg_id,
        'NotPlayLipSyncAnim': False,
        'OverrideStyle': 0,
    }
    existing = {ev.name for ev in editor.chart.events}
    seq = 0

    def fresh(prefix):
        nonlocal seq
        while True:
            cand = f'{prefix}_{seq}'
            seq += 1
            if cand not in existing:
                existing.add(cand)
                return cand

    gib_ev = editor.action(fresh('RandoLangGibberish'), speaker_name, 'EventTalk', gibberish_params)
    gib_ev.data.nxt = make_index(None)

    for ep in talk_eps:
        orig = ep.main_event.v
        sw_ev = editor.switch(
            fresh('RandoLangCheck'),
            'GameDataActor',
            'EventQueryIsGameDataBool',
            {'GameDataName': flag_name, 'Index': -1},
            true=orig,
            false=gib_ev,
        )
        ep.main_event = make_index(sw_ev)

    out, _ = editor.write('language talk gate')
    return out
