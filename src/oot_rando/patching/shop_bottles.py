"""Full bottles on a shop shelf are bought like any other item, not as bottle contents.

``DisplayShop`` sorts the selected item (``EventQueryCheckShopSelectItemName``) and
sends category 5, bottle contents (fish, potions...), through two branches:

* ``SelectItem_CheckAvailable`` (Event318): ``EventQueryIsAnyBottleEmpty``, and with
  no empty bottle ``NotAvailableTalk`` ("<item>? Ah, darn...");
* the purchase (Event27): pay, then pour the contents into an empty bottle
  (Event47).

``Shop_SelectItemName`` is the shelf's pouch actor. Ruto's Letter, the Bottle with
Milk or an empty bottle placed on a shelf is a new bottle, yet the shop puts it in
category 5 and asked for an empty one (Discord 19/11, Ruto's Letter in the Kokiri
shop). For those actors only, both switches now take the branch of a plain item
(Event310, Event77). No shop of the remake sells them natively, so native bottle
contents keep their branch. Validated in game 19/11 (Ruto's Letter bought in the
Kokiri shop with no empty bottle).
"""
from oot_rando.patching.story_fixes import _Chart
from oot_rando.formats.evfl_tools import case_target

DISPLAY_SHOP_FLOW = 'Event/EventFlow/DisplayShop.bfevfl.zs'
# Pouch actors of the full bottles the randomizer can put on a shelf.
FULL_BOTTLES = ('Item_Bottle', 'Item_Bottle_Letter', 'Item_Bottle_Milk')
BOTTLE_CATEGORY = 5
SELECTED = 'Shop_SelectItemName'
# switch event -> (event of a plain item, event of bottle contents)
BRANCHES = {'Event318': ('Event310', 'Event325'), 'Event27': ('Event77', 'Event47')}
PREFIX = 'RandoFullBottle_'
# Vanilla DisplayShop locks bomb/bombchu purchases (SelectItem_CheckAvailable Event327 and
# Outofstock_SelectBomb Event372) behind Dodongo's Cavern completion instead of owning a Bomb Bag.
BOMB_STORY_GATES = ('Event327', 'Event372')
BOMB_STORY_FLAG = 'Get_StoneOfFire_IsCompleted_Exp'
BOMB_BAG_FLAG = 'IsGet.Item_BombBag_Small'


def patch_display_shop(raw):
    """Return ``(bytes, report)``: the edited ``DisplayShop`` flow."""
    from evfl.util import make_index, make_rindex
    flow = _Chart(raw)
    report = {}
    for name, (plain_name, contents_name) in BRANCHES.items():
        switch = flow.event(name, 'SwitchEvent')
        if switch.data.actor_query.v.v != 'EventQueryCheckShopSelectItemName':
            raise ValueError('Unexpected shop item switch: ' + name)
        contents, plain = case_target(switch, BOTTLE_CATEGORY), flow.events.get(plain_name)
        if contents is None or contents.name != contents_name or plain is None:
            raise ValueError('Unexpected bottle branch in the shop flow: ' + name)
        if not any(case_target(switch, key) is plain for key in switch.data.cases if key != BOTTLE_CATEGORY):
            raise ValueError('Plain item branch not found in the shop flow: ' + name)
        following = contents
        for actor in reversed(FULL_BOTTLES):
            following = flow.switch(f'{PREFIX}{name}_{actor}', 'EventQueryIsGameDataString64',
                                    {'GameDataName': SELECTED, 'Index': -1, 'Value': actor}, plain, following)
        switch.data.cases[BOTTLE_CATEGORY] = make_index(following)
        report[name] = {'plain': plain_name, 'contents': contents_name, 'guard': following.name}
    gamedata_actor = flow.actor('GameDataActor')
    bool_query = flow.holder(gamedata_actor.queries, 'EventQueryIsGameDataBool')
    for gate_name in BOMB_STORY_GATES:
        gate = flow.event(gate_name, 'SwitchEvent')
        if (gate.data.actor_query.v.v != 'EventQueryIsGameDataBoolExp'
                or gate.data.params.data.get('GameDataName') != BOMB_STORY_FLAG):
            raise ValueError('Unexpected bomb shop gate: ' + gate_name)
        gate.data.actor = make_rindex(gamedata_actor)
        gate.data.actor_query = make_rindex(bool_query)
        gate.data.params.data = {'GameDataName': BOMB_BAG_FLAG, 'Index': -1}
        flow.expected[gate_name] = {'GameDataName': BOMB_BAG_FLAG, 'Index': -1}
        report[gate_name] = {'before': BOMB_STORY_FLAG, 'after': BOMB_BAG_FLAG}
    result, events = flow.write()
    for name, (plain_name, contents_name) in BRANCHES.items():
        guard = case_target(events[name], BOTTLE_CATEGORY)
        for actor in FULL_BOTTLES:
            if (guard is None or guard.data.params.data.get('Value') != actor
                    or case_target(guard, 0) is None or case_target(guard, 0).name != plain_name):
                raise ValueError('Full bottle guard not written: ' + name)
            guard = case_target(guard, 1)
        if guard is None or guard.name != contents_name:
            raise ValueError('Bottle contents branch lost: ' + name)
    for gate_name in BOMB_STORY_GATES:
        gate = events[gate_name]
        if (gate.data.actor_query.v.v != 'EventQueryIsGameDataBool'
                or gate.data.params.data != {'GameDataName': BOMB_BAG_FLAG, 'Index': -1}):
            raise ValueError('Bomb shop gate not updated: ' + gate_name)
    return result, report
