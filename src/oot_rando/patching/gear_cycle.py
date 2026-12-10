"""Quick gear & trade-item switching: a tap of D-pad up, down, or right does what the game does;
a double tap swaps to the next owned item in that category:
* up steps through the masks and the Lens of Truth (child; adult: the Lens);
* down swaps the Iron and Hover Boots (adult);
* right steps through currently-held trade items (child: Wake-Up Cucco / Weird Egg / Zelda's
  Letter; adult: Pocket Egg through Claim Check), reading actual pouch stock
  (``PouchData.<Item>.StockNum > 0``) and writing ``PlayerStatus.AssignableItem.{Child,Adult}``.
Ryan 07/12 (before: hold to cycle).

The remake has no menu for this (the R-button menu only takes its item category: shortcut
survey 07/12). ``Sequence/UpdateShortCutOpenHoldFrameCounter`` (gear_counter survey 06/12, 34
nodes) runs every frame outside the menus and times how long an item button (L or R) is held
in the Float ``Sequence_ShortCutOpenHoldCounter``; the item menu opens while the count is within
1..9999 (its F32 selector, node 20). With neither button held, node 32's False branch resets the
count to 0 (node 24). The D-pad branch goes there, so it only runs with no item button held, and
it keeps its own count below zero, out of the menu's range, one band per direction:

* a D-pad press (``SeqQueryControllerTrigMaskChecker``) outside that direction's tap band
  starts it (:data:`UP_TAP` / :data:`DOWN_TAP`); a press inside it (a second tap within
  :data:`TAP_WINDOW` frames) moves the count to the direction's pending band;
* every other frame an F32 selector adds the frame step (the native node 25) while the count is in
  a tap or pending band; :data:`TAP_DELAY` frames after the second tap (the game's own toggles
  done) it steps the gear and resets the count; any other count: the native reset.

A step reads the equipped name (String64 ``PlayerStatus.EquipHeadArmor`` or ``EquipBoot``, hashes
checked in the game data 06/12), finds it in the list by its murmur3 hash
(``SeqQueryCalcStringHashMurMur3`` + ``SeqQueryIsEqualU32``, as the native node 6) and writes the
next owned one (saved ``IsGet.<actor>``), then applies it with the native
``SeqSyncPlayerEquipmentAndGameData`` (``LoadBancImpl``) and
``SeqOneShotPouchTargetSyncEquipmentIndex`` (``AfterLoadSaveData``). Nothing equipped (or a gear
not in the list): the first owned one. Node layouts copied from the game's own nodes (ainb_json
dumps 06/12). The approach follows OOTRR's description (ootrando/ootrr, GPL): no code taken.

Hold-to-cycle tested in game 07/12 (boots). Double tap 07/12: the boots ended taken off with the
8-frame wait; now swapped the frame after the second press (:data:`BOOT_DELAY`).
"""
import copy

COUNTER_MODULE = 'Sequence/UpdateShortCutOpenHoldFrameCounter.module.ainb'
COUNTER = 'Sequence_ShortCutOpenHoldCounter'
EQUIP_HEAD = 'PlayerStatus.EquipHeadArmor'
EQUIP_BOOT = 'PlayerStatus.EquipBoot'
# Each gear: (equipment name written, saved "owned" flag, other names counting as it).
# Child: the masks in the original subscreen order, then the Lens of Truth; adult: the Lens.
# The Lens is one pouch item (``Armor_GlassTruth``) worn as an actor of each age
# (``Armor_Child_GlassTruth``, ``Armor_Adult_GlassTruth``: actor packs, string_survey 06/12);
# which name the game writes when it is worn is not checked in game. Amiibo masks left out.
AGE = 'Sequence_IsChildhood'          # Bool, true as child (default True)
LENS = 'IsGet.Armor_GlassTruth'
MASKS = ('Armor_Child_Mask_Keaton', 'Armor_Child_Mask_Skull', 'Armor_Child_Mask_Spooky',
         'Armor_Child_Mask_Bunny', 'Armor_Child_Mask_Goron', 'Armor_Child_Mask_Zora',
         'Armor_Child_Mask_Gerudo', 'Armor_Child_Mask_Truth')
CHILD_HEAD = tuple((mask, 'IsGet.' + mask, ()) for mask in MASKS) + (
    ('Armor_Child_GlassTruth', LENS, ('Armor_GlassTruth',)),)
ADULT_HEAD = (('Armor_Adult_GlassTruth', LENS, ('Armor_GlassTruth',)),)
BOOTS = (('Armor_Adult_HeavyBoot', 'IsGet.Armor_Adult_HeavyBoot', ()),
         ('Armor_Adult_HoverBoot', 'IsGet.Armor_Adult_HoverBoot', ()))
# Trade items cycled on double-tap D-pad right, per age: (AssignableItem enum value, PouchData actor).
# Ownership is checked via PouchData.<actor>.StockNum > 0 so consumed items (hatched egg, used
# Wake-Up Cucco, traded adult items) are never re-equipped.
PLAYER_STATUS = 'PlayerStatus'
ASSIGNABLE_ITEM = 'AssignableItem'
POUCH_DATA = 'PouchData'
STOCK_NUM = 'StockNum'
ASSIGN_CHILD = 'PlayerStatus.AssignableItem.Child'
ASSIGN_ADULT = 'PlayerStatus.AssignableItem.Adult'
CHILD_TRADE = (
    ('AlarmCucco', 'Item_AlarmCucco'),
    ('WeirdEgg', 'Item_WeirdEgg'),
    ('ZeldaLetter', 'Item_ZeldaLetter'),
)
ADULT_TRADE = (
    ('PocketEgg', 'Item_PocketEgg'),
    ('PocketCucco', 'Item_PocketCucco'),
    ('CojiroCucco', 'Item_CojiroCucco'),
    ('OddMushroom', 'Item_OddMushroom'),
    ('OddPowder', 'Item_OddPowder'),
    ('PoacherSaw', 'Item_PoacherSaw'),
    ('BrokenSword', 'Item_BrokenSword'),
    ('Prescription', 'Item_Prescription'),
    ('EyeballFrog', 'Item_EyeballFrog'),
    ('EyeDrop', 'Item_EyeDrop'),
    ('ClaimCheck', 'Item_ClaimCheck'),
)
# Bool outputs of the controller checkers (A, B, Down, L, Left, LSPush, Minus, Plus, R, Right...).
DOWN, L_BUTTON, R_BUTTON, RIGHT, UP = 2, 3, 8, 9, 11
TAP_WINDOW = 18.0        # frame steps between the two taps of a double tap
# Both swap at once, the frame after the second press, and put the new gear on. The game's own tap
# only switches the worn state (Bool PlayerStatus.IsActiveBoot / IsActiveHeadArmor) and keeps
# the selected gear (EquipBoot / EquipHeadArmor); a second tap during the first one's animation is
# ignored (memory --changes 07/12: Iron Boots on, double tap -> IsActiveBoot False, then our
# EquipBoot = Hover, never worn). The swap sets the worn state True itself.
TAP_DELAY = 0.0
BOOT_DELAY = 0.0
TRADE_DELAY = 0.0
ACTIVE_HEAD = 'PlayerStatus.IsActiveHeadArmor'
ACTIVE_BOOT = 'PlayerStatus.IsActiveBoot'       # murmur3 2792461337, found by memory --changes 07/12
SET_BOOL_NODE = 21                              # native SeqOneShotSetNonStructGameDataBool, copied
FIRE_BAND = 100.0
RIGHT_TAP, RIGHT_PENDING = -4000.0, -4500.0
UP_TAP, UP_PENDING = -3000.0, -3500.0
DOWN_TAP, DOWN_PENDING = -2000.0, -2500.0
GUID_PREFIX = '0a9a9c02-0000-4000-8000-'
# Native nodes of the counter graph (checked before patching).
HOLD_NODE, TRIG_NODE, COUNT_QUERY, ADD_NODE, DUMMY_NODE, HOLD_R_NODE, RESET_NODE = 1, 13, 19, 25, 23, 32, 24


def _in(name, value, *, uses_default=True, output_flag=False):
    flags = (['Uses Default'] if uses_default else []) + (['Is Output'] if output_flag else [])
    return {'Name': name, 'Default Value': value, 'Node Index': -1, 'Output Index': 0, 'Flags': flags}


def _linked(name, value, source, output=0):
    return {'Name': name, 'Default Value': value, 'Node Index': source, 'Output Index': output, 'Flags': []}


def _pointer(name, source, classname='const u32'):
    return {'Name': name, 'Classname': classname, 'Default Value': None, 'Node Index': source,
            'Output Index': 0, 'Flags': []}


class _Graph:
    def __init__(self, document):
        self.document = document
        self.nodes = document['Nodes']

    def add(self, node):
        index = len(self.nodes)
        node['Node Index'] = index
        node['GUID'] = f'{GUID_PREFIX}{index:012x}'
        node.setdefault('Queries', [])
        node.setdefault('Attachments', [])
        node.setdefault('XLink Actions', [])
        node.setdefault('Plugs', {})
        self.nodes.append(node)
        return index

    def user(self, name, inputs, outputs=None, query=False, properties=None):
        return self.add({'Node Type': 'UserDefined', 'Name': name, 'Flags': ['Is Query'] if query else [],
                         'Properties': properties if properties is not None else
                         {'Bool': [{'Name': 'OutputOnlyOnEnter' if query else 'ExecuteEveryFrame',
                                    'Default Value': False, 'Flags': []}]},
                         'Parameters': {'Inputs': inputs, 'Outputs': outputs or {}}})

    # --- queries -------------------------------------------------------------------------
    def get_bool(self, name):
        return self.user('SeqQueryGetNonStructGameDataBool', {
            'Int': [_in('GameDataIndex', -1, output_flag=True)], 'Bool': [_in('IsDirect', False, output_flag=True)],
            'String': [_in('GameDataFullName', name)]}, {'Bool': [{'Name': 'Value', 'Is Output': True}]}, query=True)

    def get_string64(self, name):
        return self.user('SeqQueryGetNonStructGameDataString64', {
            'Int': [_in('GameDataIndex', -1)], 'Bool': [_in('IsDirect', False, output_flag=True)],
            'String': [_in('GameDataFullName', name)]}, {'String': [{'Name': 'Value', 'Is Output': True}]}, query=True)

    def hash_of(self, text=None, source=None):
        inputs = {'String': [_linked('String', '', source) if source is not None else _in('String', text)]}
        index = self.user('SeqQueryCalcStringHashMurMur3', inputs,
                          {'Pointer': [{'Name': 'MurMur3Hash', 'Classname': 'const u32', 'Is Output': True}]},
                          query=True, properties={'Bool': [
                              {'Name': 'IsCalcHashOnInit', 'Default Value': False, 'Flags': []},
                              {'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []}]})
        if source is not None:
            self.nodes[index]['Queries'] = [source]
            self.nodes[index]['Plugs'] = {'Generic': [{'Node Index': source, 'Name': 'String'}]}
        return index

    def equal(self, a, b):
        index = self.user('SeqQueryIsEqualU32', {'Pointer': [_pointer('ValueA', a), _pointer('ValueB', b)]},
                          {'Bool': [{'Name': 'IsEqual', 'Is Output': True}]}, query=True)
        self.nodes[index]['Queries'] = [a, b]
        for source, name in ((a, 'ValueA'), (b, 'ValueB')):
            self.nodes[source]['Plugs'].setdefault('Generic', []).append({'Node Index': index, 'Name': 'MurMur3Hash'})
        return index

    # --- actions -------------------------------------------------------------------------
    def set_string64(self, name, value):
        return self.user('SeqOneShotSetNonStructGameDataString64', {
            'Int': [_in('GameDataIndex', -1)], 'String': [_in('GameDataFullName', name), _in('Value', value)]})

    def set_bool(self, name, value):
        node = copy.deepcopy(self.nodes[SET_BOOL_NODE])
        for entry in node['Parameters']['Inputs']['String']:
            if entry['Name'] == 'GameDataFullName':
                entry['Default Value'] = name
        for entry in node['Parameters']['Inputs']['Bool']:
            if entry['Name'] == 'Value':
                entry['Default Value'] = value
        return self.add(node)

    def sync_player(self):
        return self.user('SeqSyncPlayerEquipmentAndGameData', {'Bool': [_in('IsOnlyPouchPlayer', False)]})

    def sync_index(self):
        return self.user('SeqOneShotPouchTargetSyncEquipmentIndex', {})

    def set_counter(self, value):
        node = copy.deepcopy(self.nodes[RESET_NODE])
        node['Parameters']['Inputs']['Float'][0]['Default Value'] = value
        return self.add(node)

    # --- elements ------------------------------------------------------------------------
    def simultaneous(self, children):
        return self.add({'Node Type': 'Element_Simultaneous', 'Name': '', 'Flags': [],
                         'Properties': {'Int': [{'Name': 'EndPolicy', 'Default Value': 0, 'Flags': []},
                                                {'Name': 'ResultPolicy', 'Default Value': 0, 'Flags': []}]},
                         'Parameters': {'Inputs': {}, 'Outputs': {}},
                         'Plugs': {'Child': [{'Node Index': c, 'Name': ''} for c in children]}})

    def selector(self, source, output, true, false):
        node = copy.deepcopy(self.nodes[HOLD_R_NODE])
        node['Flags'] = [f for f in node['Flags'] if f != 'Is Root Node']
        node['Queries'] = [source]
        node['Parameters'] = {'Inputs': {'Bool': [_linked('Input', False, source, output)]}, 'Outputs': {}}
        node['Plugs'] = {'Generic': [{'Node Index': source, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
                         'Child': [{'Node Index': true, 'Name': 'True'}, {'Node Index': false, 'Name': 'False'}]}
        return self.add(node)

    def bands(self, cases, default):
        """F32 selector on the count: ``cases`` = [(node, min, max)], else ``default``."""
        node = copy.deepcopy(self.nodes[20])
        node['Queries'] = [COUNT_QUERY]
        node['Parameters']['Inputs']['Float'][0]['Node Index'] = COUNT_QUERY
        node['Plugs'] = {'Generic': [{'Node Index': COUNT_QUERY, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0.0}],
                         'Child': [{'Node Index': target, 'Name': '', 'Condition Min': low, 'Condition Max': high}
                                   for target, low, high in cases]
                         + [{'Node Index': default, 'Name': '', 'Is Default': True}]}
        return self.add(node)

    def get_nonstruct_struct(self, name):
        return self.user('SeqQueryGetNonStructGameDataStruct', {
            'Int': [_in('GameDataIndex', -1)], 'Bool': [_in('IsDirect', False, output_flag=True)],
            'String': [_in('GameDataFullName', name)]},
            {'Pointer': [{'Name': 'Value', 'Classname': 'const void', 'Is Output': True}]}, query=True)

    def get_struct(self, parent, name):
        index = self.user('SeqQueryGetGameDataStruct', {
            'Int': [_in('GameDataIndex', -1, output_flag=True)],
            'Bool': [_in('IsDirect', False, output_flag=True)],
            'String': [_in('GameDataName', name)],
            'Pointer': [_pointer('ParentStruct', parent, 'const void')]},
            {'Pointer': [{'Name': 'Value', 'Classname': 'const void', 'Is Output': True}]}, query=True)
        self.nodes[index]['Queries'] = [parent]
        self.nodes[parent]['Plugs'].setdefault('Generic', []).append({'Node Index': index, 'Name': 'Value'})
        return index

    def get_enum(self, parent, name):
        index = self.user('SeqQueryGetGameDataEnum', {
            'Int': [_in('GameDataIndex', -1, output_flag=True)],
            'Bool': [_in('IsDirect', False, output_flag=True)],
            'String': [_in('GameDataName', name)],
            'Pointer': [_pointer('ParentStruct', parent, 'const void')]},
            {'Pointer': [{'Name': 'Value', 'Classname': 'const u32', 'Is Output': True}]}, query=True)
        self.nodes[index]['Queries'] = [parent]
        self.nodes[parent]['Plugs'].setdefault('Generic', []).append({'Node Index': index, 'Name': 'Value'})
        return index

    def get_int(self, parent, name):
        index = self.user('SeqQueryGetGameDataInt', {
            'Int': [_in('GameDataIndex', -1)],
            'Bool': [_in('IsDirect', False, output_flag=True)],
            'String': [_in('GameDataName', name)],
            'Pointer': [_pointer('ParentStruct', parent, 'const void')]},
            {'Int': [{'Name': 'Value', 'Is Output': True}]}, query=True)
        self.nodes[index]['Queries'] = [parent]
        return index

    def equal_enum(self, enum_node, hash_node):
        index = self.user('SeqQueryIsEqualU32', {'Pointer': [_pointer('ValueA', enum_node), _pointer('ValueB', hash_node)]},
                          {'Bool': [{'Name': 'IsEqual', 'Is Output': True}]}, query=True)
        self.nodes[index]['Queries'] = [enum_node, hash_node]
        self.nodes[enum_node]['Plugs'].setdefault('Generic', []).append({'Node Index': index, 'Name': 'Value'})
        self.nodes[hash_node]['Plugs'].setdefault('Generic', []).append({'Node Index': index, 'Name': 'MurMur3Hash'})
        return index

    def set_enum(self, parent, name, value_hash):
        index = self.user('SeqOneShotSetGameDataEnum', {
            'Int': [_in('GameDataIndex', -1, output_flag=True)],
            'String': [_in('GameDataName', name)],
            'Pointer': [_pointer('ParentStruct', parent, 'const void'), _pointer('Value', value_hash)]})
        self.nodes[index]['Queries'] = [parent, value_hash]
        self.nodes[value_hash]['Plugs'].setdefault('Generic', []).append({'Node Index': index, 'Name': 'MurMur3Hash'})
        return index

    def s32_nonzero(self, source, present, absent):
        """S32 selector on a stock count: ``0`` -> ``absent``, any non-zero -> ``present``."""
        return self.add({
            'Node Type': 'Element_S32Selector',
            'Name': '',
            'Flags': [],
            'Properties': {
                'Bool': [
                    {'Name': 'ChildFrameSync', 'Default Value': False, 'Flags': []},
                    {'Name': 'IsNoSelectIfSameInstance', 'Default Value': False, 'Flags': []},
                    {'Name': 'IsNoSelectWhenChildBusy', 'Default Value': False, 'Flags': []},
                ],
                'Int': [
                    {'Name': 'CalculateTiming', 'Default Value': 0, 'Flags': []},
                    {'Name': 'InputValue', 'Default Value': 0, 'Flags': []},
                ],
            },
            'Parameters': {'Inputs': {'Int': [_linked('Input', 0, source, 0)]}, 'Outputs': {}},
            'Queries': [source],
            'Plugs': {
                'Child': [
                    {'Node Index': absent, 'Name': '', 'Condition': 0},
                    {'Node Index': present, 'Name': '', 'Is Default': True},
                ],
                'Int': [{'Node Index': source, 'Name': 'Input', 'Unknown': 0, 'Default Value': 0}],
            },
        })

    def cycle_trade(self, assign_struct, pouch_struct, age_field, items):
        """Step ``PlayerStatus.AssignableItem.<age_field>`` to the next held trade item."""
        current = self.get_enum(assign_struct, age_field)
        stocks = [self.get_int(self.get_struct(pouch_struct, actor), STOCK_NUM) for _, actor in items]
        hashes = [self.hash_of(text=enum_name) for enum_name, _ in items]
        sets = [
            self.simultaneous([
                self.set_enum(assign_struct, age_field, hv),
                self.sync_player(),
                self.sync_index(),
            ])
            for hv in hashes
        ]
        count = len(items)

        def first_owned(order):
            chosen = DUMMY_NODE
            for j in reversed(order):
                chosen = self.s32_nonzero(stocks[j], sets[j], chosen)
            return chosen

        fallback = first_owned(list(range(count)))
        pick = fallback
        for i in reversed(range(count)):
            after = first_owned([(i + k) % count for k in range(1, count)])
            same = self.equal_enum(current, hashes[i])
            pick = self.selector(same, 0, after, pick)
        return pick

    def cycle(self, equip, gears, active):
        """The step: the owned gear after the equipped one, else the first owned one; worn."""
        current = self.get_string64(equip)
        current_hash = self.hash_of(source=current)
        owned = [self.get_bool(flag) for _, flag, _ in gears]
        sets = [self.simultaneous([self.set_string64(equip, name), self.set_bool(active, True),
                                   self.sync_player(), self.sync_index()])
                for name, _, _ in gears]
        count = len(gears)

        def first_owned(order):
            chosen = DUMMY_NODE
            for j in reversed(order):
                chosen = self.selector(owned[j], 0, sets[j], chosen)
            return chosen

        fallback = first_owned(list(range(count)))
        pick = fallback
        for i in reversed(range(count)):
            after = first_owned([(i + k) % count for k in range(1, count)])
            name, _, aliases = gears[i]
            for text in reversed((name,) + tuple(aliases)):
                same = self.equal(current_hash, self.hash_of(text=text))
                pick = self.selector(same, 0, after, pick)
        return pick


def _mark_read(node, output):
    node['Parameters']['Outputs']['Bool'][output]['Is Output'] = True


def check_counter(nodes):
    """The native graph this patch expects (raises ValueError otherwise)."""
    def name(i):
        return nodes[i]['Name'] or nodes[i]['Node Type']
    expected = {HOLD_NODE: 'SeqQueryControllerHoldMaskChecker', TRIG_NODE: 'SeqQueryControllerTrigMaskChecker',
                COUNT_QUERY: 'SeqQueryGetNonStructGameDataFloat', ADD_NODE: 'SeqExecuteAddNonStructGameDataFloat',
                DUMMY_NODE: 'SeqExecuteGenericDummyAction', HOLD_R_NODE: 'Element_BoolSelector',
                RESET_NODE: 'SeqOneShotSetNonStructGameDataFloat', 20: 'Element_F32Selector',
                SET_BOOL_NODE: 'SeqOneShotSetNonStructGameDataBool'}
    if len(nodes) != 34 or any(name(i) != n for i, n in expected.items()):
        raise ValueError('Unexpected item button counter graph (already patched?).')
    hold_r = nodes[HOLD_R_NODE]
    source = hold_r['Parameters']['Inputs']['Bool'][0]
    false = [p for p in hold_r['Plugs']['Child'] if p['Name'] == 'False']
    if (source['Node Index'], source['Output Index']) != (HOLD_NODE, R_BUTTON) or [p['Node Index'] for p in false] != [RESET_NODE]:
        raise ValueError('The counter graph no longer resets when no item button is held.')
    for i in (COUNT_QUERY, ADD_NODE, RESET_NODE):
        if nodes[i]['Parameters']['Inputs']['String'][0]['Default Value'] != COUNTER:
            raise ValueError('The counter graph no longer uses ' + COUNTER)
    names = [o['Name'] for o in nodes[HOLD_NODE]['Parameters']['Outputs']['Bool']]
    if (names[UP], names[DOWN], names[RIGHT]) != ('HoldUp', 'HoldDown', 'HoldRight'):
        raise ValueError('Unexpected controller outputs.')


def patch_document(document):
    """The counter graph (``ainb`` dictionary) with the D-pad double taps. Edits ``document``."""
    graph = _Graph(document)
    nodes = graph.nodes
    check_counter(nodes)
    for output in (UP, DOWN, RIGHT):
        _mark_read(nodes[TRIG_NODE], output)

    child = graph.get_bool(AGE)

    def press(tap, pending):
        """A press: the second of a double tap moves to ``pending``, any other starts ``tap``."""
        return graph.bands([(graph.set_counter(pending), tap, tap + TAP_WINDOW)], graph.set_counter(tap))

    def fire(step):
        return graph.simultaneous([step, RESET_NODE])

    # Head gear by age; boots adult only (as child a double tap down does nothing);
    # trade items by age on double-tap right (cycles currently-held PouchData stock).
    head = graph.selector(child, 0, graph.cycle(EQUIP_HEAD, CHILD_HEAD, ACTIVE_HEAD),
                          graph.cycle(EQUIP_HEAD, ADULT_HEAD, ACTIVE_HEAD))
    boots = graph.selector(child, 0, RESET_NODE, fire(graph.cycle(EQUIP_BOOT, BOOTS, ACTIVE_BOOT)))
    player_status = graph.get_nonstruct_struct(PLAYER_STATUS)
    assignable = graph.get_struct(player_status, ASSIGNABLE_ITEM)
    pouch_data = graph.get_nonstruct_struct(POUCH_DATA)
    trade = graph.selector(child, 0,
                           graph.cycle_trade(assignable, pouch_data, 'Child', CHILD_TRADE),
                           graph.cycle_trade(assignable, pouch_data, 'Adult', ADULT_TRADE))
    idle = graph.bands([
        (ADD_NODE, UP_TAP, UP_TAP + TAP_WINDOW),
    ] + ([(ADD_NODE, UP_PENDING, UP_PENDING + TAP_DELAY)] if TAP_DELAY else []) + [
        (fire(head), UP_PENDING + TAP_DELAY, UP_PENDING + FIRE_BAND),
        (ADD_NODE, DOWN_TAP, DOWN_TAP + TAP_WINDOW),
    ] + ([(ADD_NODE, DOWN_PENDING, DOWN_PENDING + BOOT_DELAY)] if BOOT_DELAY else []) + [
        (boots, DOWN_PENDING + BOOT_DELAY, DOWN_PENDING + FIRE_BAND),
        (ADD_NODE, RIGHT_TAP, RIGHT_TAP + TAP_WINDOW),
    ] + ([(ADD_NODE, RIGHT_PENDING, RIGHT_PENDING + TRADE_DELAY)] if TRADE_DELAY else []) + [
        (fire(trade), RIGHT_PENDING + TRADE_DELAY, RIGHT_PENDING + FIRE_BAND),
    ], RESET_NODE)
    right = graph.selector(TRIG_NODE, RIGHT, press(RIGHT_TAP, RIGHT_PENDING), idle)
    down = graph.selector(TRIG_NODE, DOWN, press(DOWN_TAP, DOWN_PENDING), right)
    up = graph.selector(TRIG_NODE, UP, press(UP_TAP, UP_PENDING), down)
    for plug in nodes[HOLD_R_NODE]['Plugs']['Child']:
        if plug['Name'] == 'False':
            plug['Node Index'] = up
    return document


def patch_counter(raw):
    """``Sequence/UpdateShortCutOpenHoldFrameCounter.module.ainb`` with quick gear switching."""
    import ainb
    from oot_rando.patching.ap_mailbox import ainb_to_binary
    document = patch_document(ainb.AINB.from_binary(raw).as_dict())
    result = ainb_to_binary(document)
    check = ainb.AINB.from_binary(result).as_dict()['Nodes']
    false = [p['Node Index'] for p in check[HOLD_R_NODE]['Plugs']['Child'] if p['Name'] == 'False']
    if len(check) != len(document['Nodes']) or false != [document['Nodes'][HOLD_R_NODE]['Plugs']['Child'][1]['Node Index']]:
        raise ValueError('Quick gear switching not written as expected.')
    return result


# --- In-game inventory / equipment / controls double-tap hints (Mals/*.Product.110.sarc.zs) ---
# Highlight color tags from ActorMsg/PouchContent.msbt. Body captions use Normal.buif (which does
# not include the External_00 controller-icon PUA glyphs U+E060..U+E063, so those render as tofu
# squares), so we use clear ASCII button labels instead.
_COLOR_ON = b'\x0e\x00\x00\x03\x00\x02\x00\x03\x00'
_COLOR_OFF = b'\x0e\x00\x00\x03\x00\x02\x00\xff\xff'

POUCH_MSBT = 'ActorMsg/PouchContent.msbt'
PLUS_MENU_MSBT = 'LayoutMsg/PlusMenu_00.msbt'
ACTION_GUIDE_MSBT = 'LayoutMsg/ActionGuide_00.msbt'

HEAD_CAPTION_ACTORS = MASKS + ('Armor_GlassTruth',)
BOOT_CAPTION_ACTORS = ('Armor_Adult_HeavyBoot', 'Armor_Adult_HoverBoot')
TRADE_CAPTION_ACTORS = tuple(actor for _, actor in CHILD_TRADE + ADULT_TRADE)

_HINT_TEXTS = {
    'fr': {
        'head_caption': 'Double-appui [Croix Haut] : masques & Loupe de vérité.',
        'boot_caption': 'Double-appui [Croix Bas] : changer de bottes.',
        'trade_caption': "Double-appui [Croix Droite] : objets d'échange.",
        'ctrl_up': 'Accessoire / 2x Changer',
        'ctrl_down': 'Bottes / 2x Changer',
        'ctrl_right': 'Navi / 2x Échanges',
        'guide_head': ' Double-appui pour changer.',
        'guide_boot': ' Double-appui pour changer.',
        'guide_navi': " Double-appui pour changer d'objet d'échange.",
    },
    'en': {
        'head_caption': 'Double-tap [D-Pad Up] to cycle masks & Goggles of Truth.',
        'boot_caption': 'Double-tap [D-Pad Down] to swap Iron & Hover Boots.',
        'trade_caption': 'Double-tap [D-Pad Right] to cycle held trade items.',
        'ctrl_up': 'Toggle / 2x Cycle Accessory',
        'ctrl_down': 'Toggle / 2x Swap Boots',
        'ctrl_right': 'Navi / 2x Cycle Trade',
        'guide_head': ' Double-tap to cycle.',
        'guide_boot': ' Double-tap to cycle.',
        'guide_navi': ' Double-tap to cycle trade items.',
    },
}


def _set_msbt_raw(doc, label: str, raw_bytes: bytes) -> None:
    """Write raw MSBT message bytes (compatible with both dev and main Msbt helpers)."""
    if hasattr(doc, 'set_raw'):
        doc.set_raw(label, raw_bytes)
    else:
        doc.texts[doc.labels[label]] = raw_bytes


def _append_note(raw_bytes: bytes, note_bytes: bytes) -> bytes:
    """Append ``note_bytes`` before the trailing NUL if not already present (idempotent)."""
    body = raw_bytes[:-1] if raw_bytes.endswith(b'\x00') else raw_bytes
    if note_bytes in body:
        return body + b'\x00'
    return body + note_bytes + b'\x00'


def patch_mals_archive(raw: bytes, lang: str = 'USen') -> bytes:
    """Add permanent D-pad double-tap hints to inventory/equipment captions, controller guide,
    and action guide inside a decompressed ``Mals/<lang>.Product.110.sarc`` archive.

    Idempotent: running twice produces identical bytes.
    """
    from oot_rando.formats import byml_codec, msbt
    from oot_rando.formats.inspect_resources import sarc

    t = _HINT_TEXTS['fr'] if str(lang or '').lower().endswith('fr') else _HINT_TEXTS['en']
    files = dict(sarc(raw))
    changed = False

    def _colored_line(text: str) -> bytes:
        return b'\n' + _COLOR_ON + text.encode('utf-8') + _COLOR_OFF

    if POUCH_MSBT in files:
        doc = msbt.load(files[POUCH_MSBT])
        pouch_changed = False
        for actors, key in (
            (HEAD_CAPTION_ACTORS, 'head_caption'),
            (BOOT_CAPTION_ACTORS, 'boot_caption'),
            (TRADE_CAPTION_ACTORS, 'trade_caption'),
        ):
            suffix = _colored_line(t[key])
            for actor in actors:
                lbl = f'{actor}_Caption'
                cur = doc.get(lbl)
                if cur is not None:
                    updated = _append_note(cur, suffix)
                    if updated != cur:
                        _set_msbt_raw(doc, lbl, updated)
                        pouch_changed = True
        if pouch_changed:
            files[POUCH_MSBT] = msbt.dump(doc)
            changed = True

    if PLUS_MENU_MSBT in files:
        doc = msbt.load(files[PLUS_MENU_MSBT])
        menu_changed = False
        for lbl, key in (
            ('Pa_System_00-Pa_SystemController_00-Pa_BtnUp_00-T_GuideL_00', 'ctrl_up'),
            ('Pa_System_00-Pa_SystemController_00-Pa_BtnDown_00-T_GuideL_00', 'ctrl_down'),
            ('Pa_System_00-Pa_SystemController_00-Pa_BtnRight_00-T_GuideL_00', 'ctrl_right'),
        ):
            cur = doc.get(lbl)
            target = t[key].encode('utf-8') + b'\x00'
            if cur is not None and cur != target:
                _set_msbt_raw(doc, lbl, target)
                menu_changed = True
        used_claim = doc.get('FinishUsedSwordBigGoronChallenge')
        if used_claim is not None:
            updated = _append_note(used_claim, _colored_line(t['trade_caption']))
            if updated != used_claim:
                _set_msbt_raw(doc, 'FinishUsedSwordBigGoronChallenge', updated)
                menu_changed = True
        if menu_changed:
            files[PLUS_MENU_MSBT] = msbt.dump(doc)
            changed = True

    if ACTION_GUIDE_MSBT in files:
        doc = msbt.load(files[ACTION_GUIDE_MSBT])
        guide_changed = False
        for lbl, key in (
            ('Msg_HeadShortcut', 'guide_head'),
            ('Msg_BootShortcut', 'guide_boot'),
            ('Msg_Navi', 'guide_navi'),
        ):
            cur = doc.get(lbl)
            if cur is not None:
                updated = _append_note(cur, t[key].encode('utf-8'))
                if updated != cur:
                    _set_msbt_raw(doc, lbl, updated)
                    guide_changed = True
        if guide_changed:
            files[ACTION_GUIDE_MSBT] = msbt.dump(doc)
            changed = True

    return byml_codec.build_sarc(files) if changed else raw
