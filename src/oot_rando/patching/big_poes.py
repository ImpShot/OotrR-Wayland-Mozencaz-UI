"""Big Poes to bring back: the Poe collector's two rewards (``big_poe_first_count``, the
bottle, vanilla 5; ``big_poe_count``, the gold rupee, vanilla 10).

``Npc_Hylia_048_BottleShop`` adds 100 points (``GhostShop_CouponNum``) per Big Poe
sold. The sale compares the points held *before* the new Big Poe
(``EventQueryIsGameDataInt``: case 0 below, 1 equal, 2 above), read in the game's flow
(tools/flow_survey.py, 01/12):

* ``Event265`` against 400: below → ordinary sale, equal → the 5th Big Poe's line, whose
  sale (``Sell_AfterCheckingLoseMoney``: ``Event2``, ``Event21``, ``Event258`` equal to 400)
  gives the bottle (``Event329``); above → ``Event70``. ``Event259``, ``Event261`` and
  ``Event262`` test the same 400 for the lines after it;
* ``Event70`` against 900: below → ordinary sale, equal or above → the reward
  (``Sell_AfterCheckingLoseMoney_900``: the gold rupee, ``Event330``, ``SubEvent_GhostShop``
  completed).

For a 1st reward at N1 and a 2nd at N2 (N1 < N2): every 400 becomes 100 × (N1 − 1), the 900
becomes 100 × (N2 − 1). Not validated in game.

The 2nd reward repeats: every Big Poe sold past the 900 points runs the gold rupee again
(``Event194`` → ``Event197``, ``EventQueryCheckLoseMoneyIfSellSome``: a full wallet skips it).
Shuffled, it would hand its item over again at each sale, and a full wallet skipped it.
:func:`reward_once` gives it once, whatever the wallet, on the check's own saved flag
(set after the gift by its collection marker); later sales give nothing more.
"""
import io
from oot_rando.formats.evfl_tools import params_by_event, parse_flow

FLOW = 'Npc_Hylia_048_BottleShop'
REWARD_EVENT, REWARD_POINTS = 'Event70', 900
FIRST_EVENTS, FIRST_POINTS = ('Event2', 'Event21', 'Event258', 'Event259', 'Event261', 'Event262', 'Event265'), 400
GATE_EVENT, GATE_POINTS = 'Event265', FIRST_POINTS
POINTS = 'GhostShop_CouponNum'
PATH = f'Event/EventFlow/{FLOW}.bfevfl.zs'
REWARD_JOIN, REWARD_WALLET, REWARD_TALK, REWARD_SKIP = 'Event194', 'Event197', 'Event161', 'Event169'
SECOND_REWARD_LOCATION = 'Market 10 Big Poes'
VANILLA_COUNT, VANILLA_FIRST = 10, 5


def thresholds(count, first=VANILLA_FIRST):
    """``{event: (vanilla value, new value)}`` for a 1st reward after ``first`` Big Poes (1 to 9)
    and the 2nd after ``count`` (2 to 10, above ``first``)."""
    if type(count) is not int or not 2 <= count <= VANILLA_COUNT:
        raise ValueError('Big Poe count out of range.')
    if type(first) is not int or not 1 <= first < count:
        raise ValueError('Big Poe first reward out of range.')
    result = {REWARD_EVENT: (REWARD_POINTS, 100 * (count - 1))}
    result.update({name: (FIRST_POINTS, 100 * (first - 1)) for name in FIRST_EVENTS})
    return result


def patch_flow(raw, count, first=VANILLA_FIRST):
    """Collector flow with his rewards after ``first`` and ``count`` Big Poes. Returns new
    bytes (unchanged for 5 and 10)."""
    if (count, first) == (VANILLA_COUNT, VANILLA_FIRST):
        return raw
    flow = parse_flow(raw)
    events = {e.name: e for e in flow.flowchart.events}
    expected = params_by_event(flow)
    for name, (before, after) in thresholds(count, first).items():
        params = getattr(getattr(events.get(name), 'data', None), 'params', None)
        if params is None or params.data.get('GameDataName') != POINTS or params.data.get('Value') != before:
            raise ValueError('Unexpected Big Poe threshold: ' + name)
        params.data['Value'] = after
        expected[name]['Value'] = after
    stream = io.BytesIO()
    flow.write(stream)
    result = stream.getvalue()
    if params_by_event(parse_flow(result)) != expected:
        raise ValueError('Big Poe patch changed other parameters.')
    return result


def legacy_patch_flow(raw, count):
    """Single-threshold Big Poe patch used by generators before 0.12.26 (<= 0.8.5)."""
    if type(count) is not int or not 1 <= count <= VANILLA_COUNT:
        raise ValueError('Big Poe count out of range.')
    if count == VANILLA_COUNT:
        return raw
    reward = 100 * (count - 1)
    legacy_thresholds = {
        REWARD_EVENT: (REWARD_POINTS, reward),
        GATE_EVENT: (GATE_POINTS, min(GATE_POINTS, reward - 100)),
    }
    flow = parse_flow(raw)
    events = {e.name: e for e in flow.flowchart.events}
    expected = params_by_event(flow)
    for name, (before, after) in legacy_thresholds.items():
        params = getattr(getattr(events.get(name), 'data', None), 'params', None)
        if params is None or params.data.get('GameDataName') != POINTS or params.data.get('Value') != before:
            raise ValueError('Unexpected Big Poe threshold: ' + name)
        params.data['Value'] = after
        expected[name]['Value'] = after
    stream = io.BytesIO()
    flow.write(stream)
    result = stream.getvalue()
    if params_by_event(parse_flow(result)) != expected:
        raise ValueError('Big Poe patch changed other parameters.')
    return result


def reward_once(raw, flag):
    """The 2nd reward (shuffled) given once, whatever the wallet: ``flag`` true (its
    collection marker, set after the gift) skips it. Returns (bytes, report)."""
    from evfl.util import make_index
    from oot_rando.patching.story_fixes import _Chart
    from oot_rando.formats.evfl_tools import case_target
    flow = _Chart(raw)
    join = flow.event(REWARD_JOIN, 'JoinEvent')
    wallet = flow.event(REWARD_WALLET, 'SwitchEvent')
    talk, skip = flow.event(REWARD_TALK, 'ActionEvent'), flow.event(REWARD_SKIP, 'ActionEvent')
    if (join.data.nxt.v is not wallet or case_target(wallet, 0) is not skip
            or case_target(wallet, 1) is not talk or case_target(wallet, 2) is not talk):
        raise ValueError('Unexpected Big Poe reward.')
    guard = flow.switch('RandoBigPoeRewardCollected', 'EventQueryIsGameDataBool',
                        {'GameDataName': flag, 'Index': -1}, skip, talk)
    join.data.nxt = make_index(guard)
    result, events = flow.write()
    if events[REWARD_JOIN].data.nxt.v.name != 'RandoBigPoeRewardCollected':
        raise ValueError('Big Poe reward guard wrongly chained.')
    return result, {'flag': flag}
