"""NPC Souls (``shuffle_npc_souls``) and Languages (``shuffle_languages``) for the remake.

Both features reuse ``patching/soul_adapter.py``'s proven ``Item_Soul_*`` key-item
and ``IsGet.*`` flag pipeline:

* **NPC Souls** gate ``Npc_*`` Banc actors via ``Presence`` (and ``BoolExp`` ANDs
  when an NPC already has a vanilla ``Presence``), exactly like Enemy Souls.
  Modes: ``off``, ``regional``, ``named``, ``all``.
* **Languages** add progression items (``Hylian``, ``Gerudo``, ``Zora``, ``Goron``,
  and optionally ``Kokiri``) and prepend an ``EventQueryIsGameDataBool`` check
  onto ``Talk*`` entry points in ``Event/EventFlow/Npc_<Tribe>_*.bfevfl.zs`` so
  NPCs still appear in the world but speak gibberish from
  ``EventFlowMsg/Npc_Common_Msg.msbt`` until you learn their language.
"""
import copy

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
    'Npc_Kokiri_Mido',
    'Npc_Hylia_021_Shop_Child',
)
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
    'Hylian': 'Npc_Hylia_',
    'Gerudo': 'Npc_Gerudo_',
    'Zora': 'Npc_Zora_',
    'Goron': 'Npc_Goron_',
    'Kokiri': 'Npc_Kokiri_',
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
    return any(actor.startswith(prefix) for prefix in NPC_EXCLUDED_PREFIXES)


def npc_family_of(actor, include_folk=False):
    """Map an ``Npc_*`` Gyaml to its NPC Soul family id, or ``None``."""
    if not actor.startswith('Npc_'):
        return None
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
            if not is_proxy and (not gyaml.startswith('Npc_') or npc_excluded(gyaml, folder)):
                continue
            npcs.append({
                'resource': resource,
                'index': index,
                'folder': folder,
                'actor': gyaml,
                'hash': actor_hash,
                'presence': copy.deepcopy(actor.get('Presence')),
            })
    return npcs


def plan_npc_souls(mode, npcs, *, skip_child_zelda=False):
    """Plan NPC Soul items, Banc Presence edits, and location requirements."""
    from oot_rando.patching import child_castle_skip

    empty = {'mode': mode, 'items': [], 'edits': [], 'location_requirements': {}, 'exit_requirements': {}}
    if mode not in ('regional', 'named', 'all') or not npcs:
        return empty
    edits = []
    keys = {'NPC:Region:' + folder for folder in PROXIMITY_ONLY_REGIONS} if mode == 'regional' else set()
    for npc in npcs:
        if npc['resource'] == INTRO_SARIA_MAP and npc['hash'] == INTRO_SARIA_HASH:
            continue
        # The castle skip already hides the sleeping Talon copy. Leave its
        # Presence to that story patch; the separate ranch Talon stays gated.
        if (skip_child_zelda and npc['resource'] == child_castle_skip.CASTLE_TALON_MAP
                and npc['hash'] == str(child_castle_skip.CASTLE_TALON_HASH)):
            continue
        if mode == 'regional':
            key = 'NPC:Region:' + npc['folder']
        else:
            family = NPC_REWARD_PROXIES.get((npc['resource'], npc['hash'], npc['actor']))
            family = family or npc_family_of(npc['actor'], include_folk=(mode == 'all'))
            if family is None:
                continue
            key = 'NPC:' + family
        keys.add(key)
        item = soul_item(key)
        edits.append({
            'resource': npc['resource'],
            'index': npc['index'],
            'actor': npc['actor'],
            'hash': npc['hash'],
            'soul': key,
            'flag': FLAG_PREFIX + soul_actor(item),
            'vanilla': npc['presence'],
        })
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
    return {
        'mode': mode,
        'items': items,
        'edits': edits,
        'location_requirements': {k: sorted(v) for k, v in sorted(loc_req.items())},
        'exit_requirements': {},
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
    return {
        'mode': mode,
        'tribes': list(tribes),
        'items': items,
        'location_requirements': {k: sorted(v) for k, v in sorted(loc_req.items())},
        'exit_requirements': {},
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
    """Return the language tribe of an ``Event/EventFlow/Npc_*.bfevfl.zs`` member, or ``None``."""
    if not member_path.startswith('Event/EventFlow/Npc_') or not member_path.endswith('.bfevfl.zs'):
        return None
    stem = member_path.split('/')[-1].split('.')[0]
    if any(stem.startswith(p) for p in NPC_EXCLUDED_PREFIXES):
        return None
    for tribe, prefix in TRIBE_FLOW_PREFIX.items():
        if stem.startswith(prefix):
            return tribe
    return None


def _is_talk_entry(name):
    return (name == 'Talk' or name.startswith('Talk_')
            or name in ('FirstTalk', 'FIrstTalk', 'FirstTalkCleared', 'FIrstTalkCleard'))


def patch_npc_talk_flow(raw, tribe):
    """Wrap Talk entry points in an NPC EventFlow with a Language ``IsGet`` check.

    Returns ``(patched_bytes, count_wrapped)``; if the flow has no Talk entry
    points or no ``EventTalk`` speaker actor, returns ``(raw, 0)``.
    """
    from evfl.event import ActionEvent
    from evfl.util import make_index
    from oot_rando.formats.evfl_tools import parse_flow
    from oot_rando.patching.progressive import FlowEditor

    flow = parse_flow(raw)
    talk_eps = [ep for ep in flow.flowchart.entry_points if _is_talk_entry(ep.name) and ep.main_event and ep.main_event.v]
    if not talk_eps:
        return raw, 0

    # Find an existing EventTalk action in this flowchart to reuse its speaker actor.
    speaker_name = None
    for ev in flow.flowchart.events:
        if isinstance(ev.data, ActionEvent) and ev.data.actor and ev.data.actor.v and ev.data.actor_action and ev.data.actor_action.v:
            if ev.data.actor_action.v.v == 'EventTalk' and ev.data.actor.v.identifier.name.startswith('Npc_'):
                speaker_name = str(ev.data.actor.v.identifier)
                break
    if speaker_name is None:
        return raw, 0

    editor = FlowEditor(raw, flow.flowchart.name)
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

    wrapped = 0
    for ep in editor.chart.entry_points:
        if not _is_talk_entry(ep.name) or not ep.main_event or not ep.main_event.v:
            continue
        orig = ep.main_event.v
        sw_ev = editor.switch(
            fresh('RandoLangCheck'),
            'GameDataActor',
            'EventQueryIsGameDataBool',
            {'GameDataName': flag_name},
            true=orig,
            false=gib_ev,
        )
        ep.main_event = make_index(sw_ev)
        wrapped += 1

    out, _ = editor.write('language talk gate')
    return out, wrapped
