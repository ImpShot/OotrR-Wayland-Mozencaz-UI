"""Non-blocking HUD toast item pickups across freestanding, event, and shop gets.

Replaces Link's blocking item-hold poses, event camera hijacks, modal ``OpenGetWindow``
calls, and long waits in ``Dm_SY_Get``, ``Dm_SY_Get_WithoutPlayer``,
``Dm_SY_GetInEvent``, and ``Dm_SY_ShopGet`` with immediate pouch grants and single
HUD toasts while preserving ``MPOpen``, ``CheckHeart`` / ``CheckHeart_Shop``,
``ActionGuide``, actor cleanup, autosave, and all randomizer / Archipelago hooks.
"""
from evfl.common import Argument
from evfl.event import SubFlowEvent
from evfl.util import make_index

from oot_rando.catalog import forging, keys, souls
from oot_rando.catalog.songs import SONG_ACTOR_ITEMS
from oot_rando.catalog.tokens import is_token
from oot_rando.game.remake_world import ACTOR_ITEMS
from oot_rando.patching.event_info import reachable
from oot_rando.patching.master_sword_item import MASTER_SWORD_ACTOR
from oot_rando.patching.progressive import FlowEditor, link

DM_SY_GET_FLOW = 'Event/EventFlow/Dm_SY_Get.bfevfl.zs'
DM_SY_GET_VERSION = 6
DM_SY_GET_WITHOUT_PLAYER_FLOW = 'Event/EventFlow/Dm_SY_Get_WithoutPlayer.bfevfl.zs'
DM_SY_GET_IN_EVENT_FLOW = 'Event/EventFlow/Dm_SY_GetInEvent.bfevfl.zs'
DM_SY_SHOP_GET_FLOW = 'Event/EventFlow/Dm_SY_ShopGet.bfevfl.zs'

PREFIX = 'RandoToast_'
MAGIC_ACTORS = ('Item_FairyBless_MP', 'Item_FairyBless_MPDouble')
NATIVE_SHOP_ACTORS = (
    'Armor_Adult_AgonyStone', 'Armor_Adult_Gauntlet_Gold', 'Armor_Adult_Gauntlet_Silver',
    'Armor_Adult_GlassTruth', 'Armor_Adult_Goron', 'Armor_Adult_HeavyBoot', 'Armor_Adult_HoverBoot',
    'Armor_Adult_Zora', 'Armor_Child_AgonyStone', 'Armor_Child_Gauntlet_Goron', 'Armor_Child_GlassTruth',
    'Armor_Child_Mask_Bunny', 'Armor_Child_Mask_Gerudo', 'Armor_Child_Mask_Goron', 'Armor_Child_Mask_Keaton',
    'Armor_Child_Mask_Skull', 'Armor_Child_Mask_Spooky', 'Armor_Child_Mask_Truth', 'Armor_Child_Mask_Zora',
    'Armor_GlassTruth', 'Item_Bombchu', 'Item_Bottle_BlueFire', 'Item_Bottle_BluePotion', 'Item_Bottle_Bug',
    'Item_Bottle_Fairy', 'Item_Bottle_Fish', 'Item_Bottle_GreenPotion', 'Item_Bottle_HalfMilk', 'Item_Bottle_Poe',
    'Item_Bottle_RedPotion', 'Item_DekuStick', 'Obj_ArrowBundle_Large', 'Obj_ArrowBundle_Medium',
    'Obj_ArrowBundle_Small', 'Obj_Heart', 'Obj_MagicJar_Large', 'Obj_MagicJar_Small',
    'Obj_Rupee_Blue', 'Obj_Rupee_Gold', 'Obj_Rupee_Green', 'Obj_Rupee_Purple', 'Obj_Rupee_Red',
    'Shop_Armor_Goron', 'Shop_Armor_Zora', 'Shop_ArrowBundle_01', 'Shop_ArrowBundle_02', 'Shop_ArrowBundle_03',
    'Shop_BombBundle_01', 'Shop_BombBundle_02', 'Shop_BombBundle_03', 'Shop_BombBundle_04',
    'Shop_BombchuBundle_01', 'Shop_BombchuBundle_02', 'Shop_BombchuBundle_03', 'Shop_BombchuBundle_04',
    'Shop_BombchuBundle_05', 'Shop_BombchuBundle_06', 'Shop_BombchuBundle_07', 'Shop_BombchuBundle_08',
    'Shop_Bottle_BlueFire', 'Shop_Bottle_Bug', 'Shop_Bottle_Fairy', 'Shop_Bottle_Fish',
    'Shop_Bottle_GreenPotion', 'Shop_Bottle_HalfMilk', 'Shop_Bottle_Poe', 'Shop_Bottle_RedPotion',
    'Shop_DekuNutBundle_01', 'Shop_DekuNutBundle_02', 'Shop_DekuSeedBundle_01', 'Shop_DekuSeedBundle_02',
    'Shop_DekuStick', 'Shop_DekuStickBundle_Medium', 'Shop_Heart', 'Shop_Heart_Bundle', 'Shop_MagicJar_Small',
    'Shop_Mask_Bunny', 'Shop_Mask_Gerudo', 'Shop_Mask_Goron', 'Shop_Mask_Keaton', 'Shop_Mask_Skull',
    'Shop_Mask_Spooky', 'Shop_Mask_Truth', 'Shop_Mask_Zora', 'Shop_Sword_Giant', 'Shop_Weapon_Shield_Deku',
    'Shop_Weapon_Shield_Hylian', 'Weapon_Boomerang', 'Weapon_Hammer', 'Weapon_Range_Bow',
    'Weapon_Range_SlingShot', 'Weapon_Shield_Deku', 'Weapon_Shield_Hylian', 'Weapon_Shield_Mirror',
    'Weapon_Sword_Biggoron', 'Weapon_Sword_Giant', 'Weapon_Sword_Kokiri',
)
SHOP_TOAST_ACTORS = tuple(sorted({
    *ACTOR_ITEMS,
    *SONG_ACTOR_ITEMS,
    MASTER_SWORD_ACTOR,
    *NATIVE_SHOP_ACTORS,
    *(keys.ring_actor(f) for f in keys.RING_DUNGEONS),
    *(keys.boss_actor(f) for f in keys.BOSS_KEY_DUNGEONS),
    *(keys.map_actor(f) for f in keys.MAP_DUNGEONS),
    *(keys.compass_actor(f) for f in keys.MAP_DUNGEONS),
    *(part.actor for recipe in forging.RECIPES for part in recipe.parts),
    *(souls.soul_actor(souls.soul_item(key)) for key in souls.BY_ID),
    *(souls.soul_actor(souls.soul_item(key)) for key in souls.REGION_LABELS),
} - {''}))


def _maps(chart):
    return {e.name: e for e in chart.entry_points}, {e.name: e for e in chart.events}


def _chain(events, *names):
    objs = [events[n] for n in names]
    for cur, nxt in zip(objs, objs[1:]):
        cur.data.nxt = make_index(nxt)
    objs[-1].data.nxt = make_index(None)
    return objs[0]


def _set_param(editor, event, key, value):
    if event.data.params is None or key not in event.data.params.data:
        raise ValueError(f'Missing parameter {event.name}.{key}')
    event.data.params.data[key] = value
    editor.expected[event.name][key] = value


def _sync_subflows(chart, entry):
    entry._sub_flow_event_indices = sorted({
        chart.events.index(ev)
        for ev in reachable(entry.main_event.v)
        if isinstance(ev.data, SubFlowEvent) or type(ev.data).__name__ == 'SubFlowSwitchEvent'
    })


def patch_dm_sy_get(raw: bytes) -> tuple[bytes, dict]:
    """Bypass Link's hold-up pose, modal window, and gauge waits in ``Dm_SY_Get`` while keeping single HUD toast."""
    editor = FlowEditor(raw, 'Dm_SY_Get')
    chart = editor.chart
    entries, events = _maps(chart)
    if entries['Dm_SY_Get'].main_event.v is not events.get('Event158'):
        raise ValueError('Dm_SY_Get toast patch already applied or unexpected entry.')
    for required in ('CheckHeart', 'CheckHeart_Shop', 'MPOpen', 'PouchAddItem'):
        if required not in entries:
            raise ValueError('Missing Dm_SY_Get entry point: ' + required)

    played = editor.action(PREFIX + 'Played', 'PouchSystemActor', 'EventTriggerSetHavePlayedGetEvent', None)
    entries['PouchAddItem'].main_event = make_index(events['Event38'])
    events['Event38'].data.nxt = make_index(played)
    played.data.nxt = make_index(events['Event43'])
    # Bypass native Event45 (EventTriggerRequestOpenPickUpWindow) and Event37 wait;
    # custom HUD toasts are rendered exclusively by the companion mod.
    events['Event176'].data.nxt = make_index(events['Event123'])
    events['Event181'].data.cases = {
        k: make_index(events['Event176' if k == 1 else 'Event123']) for k in range(5)
    }

    # Keep CheckHeart and CheckHeart_Shop non-blocking (~7 frames total instead of
    # freezing Link for the ~2s Heart Container fill animation) while preserving the
    # 2f pre-settle wait, 3f post-cure wait (Event105/Event48), and 2f post-start
    # settle wait after IsWaitEnd=False so the Heart HUD animation starts and commits
    # asynchronously while Link keeps moving. MPOpen keeps IsWaitEnd=True (fires once).
    wait_heart_pre = editor.action(PREFIX + 'WaitHeartPre', 'EventSystemActor', 'EventWait',
                                   {'Frames': 2, 'IsWaitEnd': True})
    wait_heart_post = editor.action(PREFIX + 'WaitHeartPost', 'EventSystemActor', 'EventWait',
                                    {'Frames': 2, 'IsWaitEnd': True})
    wait_heart_shop_pre = editor.action(PREFIX + 'WaitHeartShopPre', 'EventSystemActor', 'EventWait',
                                        {'Frames': 2, 'IsWaitEnd': True})
    wait_heart_shop_post = editor.action(PREFIX + 'WaitHeartShopPost', 'EventSystemActor', 'EventWait',
                                         {'Frames': 2, 'IsWaitEnd': True})
    wait_mp_pre = editor.action(PREFIX + 'WaitMPPre', 'EventSystemActor', 'EventWait',
                                {'Frames': 3, 'IsWaitEnd': True})

    _set_param(editor, events['Event147'], 'IsWaitEnd', False)
    events['Event146'].data.nxt = make_index(wait_heart_pre)
    events['Event10'].data.nxt = make_index(wait_heart_pre)
    wait_heart_pre.data.nxt = make_index(events['Event103'])
    events['Event103'].data.nxt = make_index(events['Event105'])
    events['Event105'].data.nxt = make_index(events['Event147'])
    events['Event147'].data.nxt = make_index(wait_heart_post)
    wait_heart_post.data.nxt = make_index(None)

    _set_param(editor, events['Event19'], 'IsWaitEnd', False)
    events['Event24'].data.nxt = make_index(wait_heart_shop_pre)
    wait_heart_shop_pre.data.nxt = make_index(events['Event53'])
    events['Event53'].data.nxt = make_index(events['Event48'])
    events['Event48'].data.nxt = make_index(events['Event19'])
    events['Event19'].data.nxt = make_index(wait_heart_shop_post)
    wait_heart_shop_post.data.nxt = make_index(None)

    events['Event159'].data.nxt = make_index(wait_mp_pre)
    wait_mp_pre.data.nxt = make_index(events['Event174'])
    events['Event174'].data.nxt = make_index(None)

    wait_pouch = editor.action(PREFIX + 'WaitPouch', 'EventSystemActor', 'EventWait',
                               {'Frames': 2, 'IsWaitEnd': True})
    entries['Dm_SY_Get'].main_event = make_index(events['Event118'])
    events['Event118'].data.nxt = make_index(events['Event55'])
    events['Event55'].data.nxt = make_index(events['Event36'])
    events['Event36'].data.nxt = make_index(events['Event177'])
    events['Event177'].data.cases = {0: make_index(events['Event175']), 1: make_index(events['Event115'])}
    events['Event175'].data.nxt = make_index(events['Event115'])
    events['Event115'].data.cases = {k: make_index(events['Event44' if k == 1 else 'Event100']) for k in range(5)}
    events['Event44'].data.nxt = make_index(events['Event100'])
    events['Event100'].data.nxt = make_index(wait_pouch)
    wait_pouch.data.nxt = make_index(events['Event42'])
    events['Event42'].data.nxt = make_index(events['Event124'])
    events['Event124'].data.nxt = make_index(events['Event65'])

    touched = ['Dm_SY_Get', 'PouchAddItem', 'CheckHeart', 'CheckHeart_Shop', 'MPOpen']
    for ep_name in touched:
        _sync_subflows(chart, entries[ep_name])

    result, _ = editor.write('Dm_SY_Get toast patch')
    return result, {'flow': 'Dm_SY_Get', 'entries': touched, 'version': DM_SY_GET_VERSION}


def patch_dm_sy_get_without_player(raw: bytes) -> tuple[bytes, dict]:
    """Bypass camera hijack and OpenGetWindow in ``Dm_SY_Get_WithoutPlayer``."""
    editor = FlowEditor(raw, 'Dm_SY_Get_WithoutPlayer')
    chart = editor.chart
    entries, events = _maps(chart)
    if PREFIX + 'MPOpen' in events or events['Event15'].data.nxt.v is not events.get('Event18'):
        raise ValueError('Dm_SY_Get_WithoutPlayer toast patch already applied or unexpected flow.')

    mp_open = editor.subflow(PREFIX + 'MPOpen', 'Dm_SY_Get', 'MPOpen', None)
    played = editor.action(PREFIX + 'Played', 'PouchSystemActor', 'EventTriggerSetHavePlayedGetEvent', None)
    wait_pouch = editor.action(PREFIX + 'WaitPouch', 'EventSystemActor', 'EventWait',
                               {'Frames': 2, 'IsWaitEnd': True})
    death = editor.action(PREFIX + 'Death', 'PouchContentGuestPerformer', 'EventTriggerRequestDeath', {'DeathReason': 10})
    after_guide = events['Event8'].data.nxt.v
    events['Event15'].data.nxt = make_index(events['Event12'])
    events['Event12'].data.nxt = make_index(events['Event2'])
    events['Event2'].data.nxt = make_index(events['Event9'])
    events['Event9'].data.cases = {0: make_index(events['Event7']), 1: make_index(events['Event10']),
                                    2: make_index(events['Event3']), 3: make_index(events['Event3']), 4: make_index(events['Event3'])}
    events['Event10'].data.nxt = make_index(mp_open)
    mp_open.data.nxt = make_index(events['Event3'])
    events['Event0'].data.nxt = make_index(events['Event17'])
    events['Event17'].data.nxt = make_index(played)
    # Bypass native Event11 (EventTriggerRequestOpenPickUpWindow); companion mod renders custom HUD toasts.
    played.data.nxt = make_index(wait_pouch)
    wait_pouch.data.nxt = make_index(events['Event8'])
    events['Event8'].data.nxt = make_index(events['Event6'])
    _set_param(editor, events['Event6'], 'IsWaitEnd', False)
    events['Event6'].data.nxt = make_index(death)
    death.data.nxt = make_index(after_guide)
    _sync_subflows(chart, entries['Dm_SY_Get_WithoutPlayer'])

    result, _ = editor.write('Dm_SY_Get_WithoutPlayer toast patch')
    return result, {'flow': 'Dm_SY_Get_WithoutPlayer', 'entries': ['Dm_SY_Get_WithoutPlayer'], 'version': 4}


def patch_dm_sy_get_in_event(raw: bytes) -> tuple[bytes, dict]:
    """Bypass Link poses, cameras, and waits across ``Dm_SY_GetInEvent`` entry points."""
    editor = FlowEditor(raw, 'Dm_SY_GetInEvent')
    chart = editor.chart
    entries, events = _maps(chart)
    if entries['GetInEvent_NotTurn_NotNpc'].main_event.v is not events.get('Event280'):
        raise ValueError('Dm_SY_GetInEvent toast patch already applied or unexpected flow.')

    actor_arg = {'ActorName': Argument('ActorName')}
    give_arg = {'IsGetInEvent': False, 'ActorName': Argument('ActorName')}
    for suffix, flow, ep, params in (
        ('BiggoronHeart', 'Dm_SY_Get', 'CheckHeart', actor_arg),
        ('MaskHeart', 'Dm_SY_Get', 'CheckHeart', actor_arg),
        ('DemoHeart', 'Dm_SY_Get', 'CheckHeart', actor_arg),
        ('GoronGive', 'GetPouchContent', 'GetPouchContentByActorName_ForGetInEvent', give_arg),
        ('GoronHeart', 'Dm_SY_Get', 'CheckHeart', actor_arg),
        ('GoronGuide', 'ActionGuide', 'ActionGuide', actor_arg),
        ('LetterGive', 'GetPouchContent', 'GetPouchContentByActorName_ForGetInEvent', give_arg),
        ('LetterHeart', 'Dm_SY_Get', 'CheckHeart', actor_arg),
        ('LetterGuide', 'ActionGuide', 'ActionGuide', actor_arg),
    ):
        events[PREFIX + suffix] = editor.subflow(PREFIX + suffix, flow, ep, params)

    direct_chains = {
        'GetInEvent': ('Event29', 'Event342', 'Event19'),
        'GetInEvent_NotTurn': ('Event90', 'Event386', 'Event96'),
        'GetInEventItemSwordMedigoron': ('Event90', 'Event386', 'Event96'),
        'GetInEvent_NotTurn_Fado': ('Event90', 'Event386', 'Event96'),
        'GetInEvent_NotTurn_NotNpc': ('Event313', 'Event385', 'Event281'),
        'GetInEvent_NotTurn_NotNpc_Dampe': ('Event571', 'Event551', 'Event281'),
        'GetInEvent_NotTurn_PosCamera': ('Event505', 'Event504', 'Event281'),
        'GetInEvent_NotTurnForPosCamera': ('Event57', 'Event31', 'Event281'),
        'GetInEvent_NotTurnForPosCamera_BigGoron': ('Event57', 'Event31', 'Event281'),
        'GetInEvent_NotTurn_PosCam_InvNPC': ('Event754', 'Event753', 'Event281'),
        'GetInEvent_NotTurn_BombBag': ('Event471', 'Event486', 'Event472'),
        'GetInEvent_NotTurn_FixedCamera_WarpLink': ('Event159', 'Event530', 'Event515'),
        'GetInEvent_Poeshop': ('Event779', 'Event786', 'Event787'),
        'GetInEventItemSwordBiggoron': ('Event334', PREFIX + 'BiggoronHeart', 'Event281'),
        'GetInEvent_Mask': ('Event373', PREFIX + 'MaskHeart', 'Event774'),
        'GetInEvent_NotTurn_DisplayGet': ('Event146', 'Event656', 'Event96'),
        'GetInEvent_NotTurn_2DShop': ('Event193', 'Event194', 'Event20', 'Event430', 'Event152', 'Event160', 'Event153', 'Event166'),
        'GetInEvent_FishingRod': ('Event192',),
        'GetInEvent_DemoNotLookAtTurnOff': ('Event3', PREFIX + 'DemoHeart'),
        'GetInEvent_Demo_NotLookatObjectEntry': ('Event118', 'Event111'),
        'GetInEvent_NotLookatObjectTurnOff': ('Event118', 'Event111'),
        'GetInEvent_Goron': (PREFIX + 'GoronGive', PREFIX + 'GoronHeart', PREFIX + 'GoronGuide', 'Event121', 'Event404', 'Event403'),
        'GetInEvent_Zeldaletter': ('Event335', PREFIX + 'LetterGive', PREFIX + 'LetterHeart', PREFIX + 'LetterGuide', 'Event405'),
        'GetInEventInBottle': ('Event34', 'Event35'),
        'GetInEventInEquipedBottle': ('Event4', 'Event140', 'Event148'),
        'GetInEventInBottle_FindOutCucco': ('Event458', 'Event35'),
        'GetInEventInBottle_2DShop': ('Event433', 'Event436', 'Event437', 'Event432', 'Event439', 'Event434', 'Event440'),
        'GetInEventInBottle_BlueBottleShop': ('Event646', 'Event657', 'Event683', 'Event432', 'Event439', 'Event434', 'Event440'),
    }
    _set_param(editor, events['Event335'], 'IsWaitEnd', False)
    for ep_name, names in direct_chains.items():
        entries[ep_name].main_event = make_index(_chain(events, *names))

    for suffix, src, dst in (
        ('WaitFairyMP', 'Event110', 'Event554'),
        ('WaitFairyDef', 'Event173', 'Event245'),
        ('WaitFairyMPDouble', 'Event46', 'Event50'),
    ):
        wait_ev = editor.action(PREFIX + suffix, 'EventSystemActor', 'EventWait',
                                {'Frames': 3, 'IsWaitEnd': True})
        events[src].data.nxt = make_index(wait_ev)
        wait_ev.data.nxt = make_index(events[dst])
    for gauge in ('Event116', 'Event245', 'Event50'):
        events[gauge].data.nxt = make_index(events['Event111'])
    events['Event111'].data.nxt = make_index(None)

    touched = list(direct_chains) + ['GetInEvent_GreatFairyDin', 'GetInEvent_GreatFairyCourge', 'GetInEvent_GreatFairyWisdom']
    for ep_name in touched:
        _sync_subflows(chart, entries[ep_name])

    result, _ = editor.write('Dm_SY_GetInEvent toast patch')
    return result, {'flow': 'Dm_SY_GetInEvent', 'entries': touched}


def patch_dm_sy_shop_get(raw: bytes, extra_actors=()) -> tuple[bytes, dict]:
    """Bypass Link's shop pose, zoom camera, and modal OpenGetWindow in ``Dm_SY_ShopGet``."""
    editor = FlowEditor(raw, 'Dm_SY_ShopGet')
    chart = editor.chart
    entries, events = _maps(chart)
    if entries['ShopGet_Common'].main_event.v is not events.get('Event42'):
        raise ValueError('Dm_SY_ShopGet toast patch already applied or unexpected flow.')

    clean_extra = sorted({a for a in (extra_actors or ()) if isinstance(a, str) and a and not is_token(a)})
    shop_actors = sorted(a for a in (set(SHOP_TOAST_ACTORS) | set(clean_extra)) if a and not is_token(a))

    mp_open = editor.subflow(PREFIX + 'ShopMPOpen', 'Dm_SY_Get', 'MPOpen', None)
    fallback = editor.action(PREFIX + 'ShopPlayed', 'PouchSystemActor', 'EventTriggerSetHavePlayedGetEvent', None)
    dispatch = fallback
    for actor in reversed(shop_actors):
        show = editor.subflow(f'{PREFIX}ShopShow_{actor}', 'GetPouchContent', 'DisplayGetByActorName', {'ActorName': actor})
        if actor in MAGIC_ACTORS:
            link(show, mp_open)
        dispatch = editor.switch(
            f'{PREFIX}IsShop_{actor}', 'GameDataActor', 'EventQueryIsGameDataString64',
            {'GameDataName': 'Shop_SelectItemName', 'Index': -1, 'Value': actor}, show, dispatch,
        )
    entries['ShopGet_Common'].main_event = make_index(events['Event9'])
    events['Event9'].data.nxt = make_index(events['Event6'])
    events['Event6'].data.nxt = make_index(events['Event72'])
    events['Event72'].data.nxt = make_index(dispatch)
    _sync_subflows(chart, entries['ShopGet_Common'])

    result, _ = editor.write('Dm_SY_ShopGet toast patch')
    return result, {'flow': 'Dm_SY_ShopGet', 'entries': ['ShopGet_Common'], 'extra_actors': clean_extra}
