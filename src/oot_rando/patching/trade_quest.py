"""Adult trade quest with shuffled trade items (``adult_trade``: Vanilla Reduced, Pocket Cucco and
Claim Check, Shuffled).

The remake runs the adult trade quest as one challenge, :data:`CHALLENGE`, whose steps decide what
each trader says and accepts (flow surveys 06/12: every trader tests both the item in the pouch
and ``SubEvent_GetSwordBigGoron_IsAfter_<Step>_Exp``). A trade item found in a chest is therefore
not enough: the quest must stand where that item's own giver leaves it. For each shuffled trade
item the seed adds, as Ganon's Boss Key on its goal (``patching/ganon_key.py``):

* a GameData BoolExp ``RandoTrade_<Actor>_Ready`` = the item's ``IsGet`` flag (and, for the
  Pocket Cucco, not past the cucco's own steps), watched every frame by ``Sequence/MainUpdate``;
* an entry of ``Dm_SY_GetInEvent`` that advances :data:`CHALLENGE` to the item's step (the step
  its giver sets), then sets the saved ``RandoTrade_<Actor>.Given``, so it runs once.

A found timed item (Odd Mushroom, Eyeball Frog, Eyedrops) never spoils: its step leaves the
quest's timer expression :data:`TIMER_EXP` (an OR of one term per timed step). The rest of the
chain keeps its vanilla timers. Anju's Pocket Egg check gives a random item (``full_randomizer``).

Shuffled: every trader's hand-over is a check (``extra_sources.TRADE_EVENTS``). Each trade already
starts from showing its item, whatever the quest step (``ShowItemReplaceEventParam`` of the
traders, pack surveys 06/12), except Anju's cucco trade, chosen by her talk on the quest step:
:func:`anju_any_order` makes her trade whenever the Pocket Cucco is in the pouch. The timer
expression is never true (:func:`timer_off`): no trade item spoils, and warping is allowed.
Not validated in game.
"""
from oot_rando.catalog.hashing import murmur3
from oot_rando.formats import byml_codec
from oot_rando.logic import rando_options

CHALLENGE = 'SubEvent_GetSwordBigGoron'
MAIN_UPDATE = 'Sequence/MainUpdate.module.ainb'
QUERY_MODULE = 'Sequence/_LocalModule_120e5b3ceb1b.module.ainb'
DONOR_FLOW = 'Goto_HyruleCastle'    # a flow with the ChallengeSystemActor, copied into the item-get flow
TIMER_EXP = 'SubEvent_GetSwordBigGoron_TimerCountingStep'
# The adult trade sequence, first to last: (AP item, pouch actor, step its giver leaves the quest
# at, timed step or None). The Pocket Egg and the Pocket Cucco count as one (the counter's 10).
CHAIN = (
    ('Pocket Egg', 'Item_PocketEgg', 'WaitEggHatch', None),
    ('Cojiro', 'Item_CojiroCucco', 'Step03', None),
    ('Odd Mushroom', 'Item_OddMushroom', 'Step04', 'Step04'),
    ('Odd Potion', 'Item_OddPowder', 'Step05', None),
    ('Poachers Saw', 'Item_PoacherSaw', 'Step06', None),
    ('Broken Sword', 'Item_BrokenSword', 'Step07', None),
    ('Prescription', 'Item_Prescription', 'Step08', None),
    ('Eyeball Frog', 'Item_EyeballFrog', 'Step09', 'Step09'),
    ('Eyedrops', 'Item_EyeDrop', 'Step10', 'Step10'),
    ('Claim Check', 'Item_ClaimCheck', 'Step11', None),
)
POCKET_CUCCO = ('Pocket Cucco', 'Item_PocketCucco', 'EggHatched', None)
CHAIN_LENGTH = len(CHAIN)          # 10: the counter of Vanilla Reduced
if tuple(row[0] for row in CHAIN) != rando_options.ADULT_TRADE_SEQUENCE:
    raise ValueError('Trade chain differs from rando_options.ADULT_TRADE_SEQUENCE.')
BY_ITEM = {row[0]: row for row in CHAIN + (POCKET_CUCCO,)}
# Not moved back: the Pocket Cucco found after the Claim Check already jumped the quest further.
GUARDS = {'Pocket Cucco': f'{CHALLENGE}_IsAfter_Step01_01_Exp'}
OP_BOOL, OP_EXP, OP_NOT, OP_AND, OP_OR = 0, 10, 5, 3, 4


def counted_item(count):
    """The trade item Vanilla Reduced shuffles: the ``count``-th from the end (1: Claim Check)."""
    return rando_options.counted_trade_item(count)


def names(item):
    actor = BY_ITEM[item][1]
    return {'ready': f'RandoTrade_{actor}_Ready', 'given': f'RandoTrade_{actor}.Given',
            'event': f'RandoTrade_{actor}'}


def record(item):
    """The quest jump of ``item``, as an ``ap_mailbox`` reception record (style ``steps``)."""
    found = names(item)
    return {'key': 'trade_' + BY_ITEM[item][1], 'event': found['event'], 'style': 'steps',
            'got': found['given'], 'item': item, 'steps': [[CHALLENGE, BY_ITEM[item][2]]]}


def ready_program(item):
    program = [[OP_BOOL, murmur3('IsGet.' + BY_ITEM[item][1])]]
    if item in GUARDS:
        program += [[OP_EXP, murmur3(GUARDS[item])], [OP_NOT], [OP_AND]]
    return program


def timer_program(program, steps):
    """``program`` (the timer OR, one term per timed step) without the terms of ``steps``.

    A term is ``[1, challenge] [2, step] [18, timer] [16, 1] [5] [3]``; the terms are joined by
    trailing ORs. Raises if the program does not have that shape."""
    ops = [list(step) for step in program]
    terms, index = [], 0
    while index < len(ops) and ops[index][0] == 1:
        term = ops[index:index + 6]
        if len(term) != 6 or [s[0] for s in term] != [1, 2, 18, 16, 5, 3]:
            raise ValueError('Unexpected trade timer expression.')
        terms.append(term)
        index += 6
    if not terms or ops[index:] != [[OP_OR]] * (len(terms) - 1):
        raise ValueError('Unexpected trade timer expression.')
    drop = {murmur3(step) for step in steps}
    if not drop <= {term[1][1] for term in terms}:
        raise ValueError('Timed step missing from the trade timer expression.')
    kept = [term for term in terms if term[1][1] not in drop]
    if not kept:
        raise ValueError('Every timed step dropped from the trade timer expression.')
    return [s for term in kept for s in term] + [[OP_OR]] * (len(kept) - 1)


def timer_steps(items):
    return sorted({BY_ITEM[item][3] for item in items if BY_ITEM[item][3]})


def add_expressions(gamedata_raw, items):
    """GameData with each item's Ready BoolExp, its saved Given Bool, and the quest timer without
    the timed steps of ``items``. Returns bytes."""
    from oot_rando.game.tracking_metadata import add_saved_flags
    document = byml_codec.load(gamedata_raw)
    data = document['root']['Data']
    expressions = {int(e['Hash']): e for e in data['BoolExp']}
    for item in items:
        name = names(item)['ready']
        if murmur3(name) in expressions:
            raise ValueError('Trade quest condition already present: ' + name)
        data['BoolExp'].append({'Hash': byml_codec.U32(murmur3(name)), 'ResetTypeValue': 0, 'SaveFileIndex': -1,
                                'Values': [[byml_codec.U64(v) for v in step] for step in ready_program(item)]})
    steps = timer_steps(items)
    if steps:
        timer = expressions.get(murmur3(TIMER_EXP))
        if timer is None:
            raise ValueError('Trade timer expression missing: ' + TIMER_EXP)
        timer['Values'] = [[byml_codec.U64(v) for v in step]
                           for step in timer_program([[int(v) for v in s] for s in timer['Values']], steps)]
    return add_saved_flags(byml_codec.dump(document), {names(item)['given']: False for item in items})


def expressions_applied(gamedata_raw, vanilla_raw, items):
    data = byml_codec.load(gamedata_raw)['root']['Data']
    entries = {int(e['Hash']): [[int(v) for v in s] for s in e['Values']] for e in data['BoolExp']}
    saved = {int(e['Hash']) for e in data['Bool'] if e.get('SaveFileIndex') == 0}
    if not all(entries.get(murmur3(names(item)['ready'])) == ready_program(item)
               and murmur3(names(item)['given']) in saved for item in items):
        return False
    vanilla = {int(e['Hash']): [[int(v) for v in s] for s in e['Values']]
               for e in byml_codec.load(vanilla_raw)['root']['Data']['BoolExp']}
    timer = vanilla[murmur3(TIMER_EXP)]
    steps = timer_steps(items)
    return entries.get(murmur3(TIMER_EXP)) == (timer_program(timer, steps) if steps else timer)


def patch_main_update(raw, module_raw, items):
    """MainUpdate with one watcher per item (``ganon_key.add_watcher``). Returns bytes."""
    from oot_rando.patching.ganon_key import add_watcher
    for index, item in enumerate(items):
        found = names(item)
        raw = add_watcher(raw, module_raw, found['ready'], found['given'], found['event'],
                          f'0a9a9c03-{index:04x}-4000-8000-', 'Trade quest ' + item)
    return raw


# --- Shuffled ---------------------------------------------------------------------------------
NO_TIMER = 'RandoTrade.NoTimer'       # saved Bool, always false: the timer expression reads it
ANJU_FLOW_NAME = 'Npc_Hylia_049_Adult'
ANJU_FLOW = f'Event/EventFlow/{ANJU_FLOW_NAME}.bfevfl.zs'
# Her talk once Talon is awake (Event31, quest past Step01_01): Event182 asked "past Step02?",
# case 0 (true) the plain talk Event292, case 1 her cucco trade Event304.
ANJU_GATE, ANJU_STEP_TEST, ANJU_TRADE, ANJU_TALK = 'Event31', 'Event182', 'Event304', 'Event292'
ANJU_SWITCH = 'RandoTrade_AnjuHasCucco'


def timer_off_program():
    return [[OP_BOOL, murmur3(NO_TIMER)]]


def timer_off(gamedata_raw):
    """GameData whose trade timer expression is never true (and the saved Bool it reads). Bytes."""
    from oot_rando.game.tracking_metadata import add_saved_flags
    document = byml_codec.load(gamedata_raw)
    timer = {int(e['Hash']): e for e in document['root']['Data']['BoolExp']}.get(murmur3(TIMER_EXP))
    if timer is None:
        raise ValueError('Trade timer expression missing: ' + TIMER_EXP)
    timer['Values'] = [[byml_codec.U64(v) for v in step] for step in timer_off_program()]
    return add_saved_flags(byml_codec.dump(document), {NO_TIMER: False})


def timer_off_applied(gamedata_raw):
    data = byml_codec.load(gamedata_raw)['root']['Data']
    timer = {int(e['Hash']): [[int(v) for v in s] for s in e['Values']] for e in data['BoolExp']}.get(murmur3(TIMER_EXP))
    saved = {int(e['Hash']) for e in data['Bool'] if e.get('SaveFileIndex') == 0}
    return timer == timer_off_program() and murmur3(NO_TIMER) in saved


def anju_any_order(raw):
    """Anju's flow whose talk (Talon awake) trades whenever the Pocket Cucco is in the pouch,
    instead of only at the quest's Step02. Returns ``(bytes, 1)``."""
    from evfl.util import make_index
    from oot_rando.patching.progressive import FlowEditor
    editor = FlowEditor(raw, ANJU_FLOW_NAME)
    events = {e.name: e for e in editor.chart.events}
    if ANJU_SWITCH in events:
        raise ValueError("Anju's cucco trade already patched.")
    gate = events.get(ANJU_GATE)
    cases = getattr(getattr(gate, 'data', None), 'cases', None) or {}
    target = getattr(cases.get(0), 'v', None)
    test = events.get(ANJU_STEP_TEST)
    test_cases = getattr(getattr(test, 'data', None), 'cases', None) or {}
    if (getattr(target, 'name', None) != ANJU_STEP_TEST
            or getattr(test_cases.get(0), 'v', None) is not events.get(ANJU_TALK)
            or getattr(test_cases.get(1), 'v', None) is not events.get(ANJU_TRADE)):
        raise ValueError("Unexpected talk of Anju (adult trade).")
    switch = editor.switch(ANJU_SWITCH, 'PouchSystemActor', 'EventQueryIsExistInPouch',
                           {'Actor': BY_ITEM['Pocket Cucco'][1], 'Num': 1}, events[ANJU_TRADE], events[ANJU_TALK])
    gate.data.cases[0] = make_index(switch)
    result, checked = editor.write("Anju's cucco trade")
    written = {e.name: e for e in checked.flowchart.events}
    if written[ANJU_GATE].data.cases[0].v.name != ANJU_SWITCH:
        raise ValueError("Anju's cucco trade not written as expected.")
    return result, 1
