"""Non-blocking HUD pickup toasts in ``GetPouchContent`` and ``ActionGuide``.

Replaces modal ``SystemTextNPC:EventTalk`` item-get dialogs in ``GetPouchContent``
with ``UISystemActor:EventTriggerRequestOpenPickUpWindow`` +
``UISystemActor:EventTriggerRequestOpenSimpleInfo`` (``SimpleInfo_00`` banner) +
``PouchSystemActor:EventTriggerSetHavePlayedGetEvent``, bypasses the 60-frame rupee
close stall, and severs the vanilla ``ActionGuide`` / ``ActionGuideForShop`` modal
tutorial tails (``Event44`` / ``Event88``) after all randomizer item-get hooks.
"""
from __future__ import annotations

from oot_rando.formats.evfl_tools import case_target, links_to
from oot_rando.patching.event_info import reachable
from oot_rando.patching.progressive import FlowEditor, link

GET_POUCH_CONTENT_FLOW = 'Event/EventFlow/GetPouchContent.bfevfl.zs'
ACTION_GUIDE_FLOW = 'Event/EventFlow/ActionGuide.bfevfl.zs'
SIMPLE_INFO_TOAST_TYPE = 27  # CannotUseUnsupportedAmiibo in LayoutMsg/SimpleInfo_00.msbt

POUCH_TOAST_ENTRIES = (
    'GetPouchContent', 'DisplayGetByActorName', 'DisplayRutoGetByActorName',
    'PushToEmptyBottle', 'PushToSelectedBottle',
)
GUIDE_ENTRIES = ('ActionGuide', 'ActionGuideForShop')
OCARINA_GUIDE_ENTRY = 'OpenActionGuideSceenForOcarina'
MODAL_GUIDE_TAILS = ('Event44', 'Event88')
NOOP_FLAG = 'UI_IsNeedOpenShortCutActionGuide'


def _sync_subflow_indices(chart, entry) -> None:
    from evfl.event import SubFlowEvent
    reached = {id(ev) for ev in reachable(entry.main_event.v)} if entry.main_event.v is not None else set()
    entry._sub_flow_event_indices = [
        idx for idx, ev in enumerate(chart.events) if id(ev) in reached and isinstance(ev.data, SubFlowEvent)
    ]


def _next_of(event):
    nxt = getattr(event.data, 'nxt', None)
    return nxt.v if nxt is not None else None


def patch_get_pouch_content(raw: bytes) -> tuple[bytes, dict]:
    """Replace modal ``OpenGetWindow*`` dialogs in ``GetPouchContent`` with HUD toasts."""
    from evfl.common import Argument
    from evfl.util import make_index

    editor = FlowEditor(raw, 'GetPouchContent')
    chart = editor.chart
    entries = {e.name: e for e in chart.entry_points}
    events = {e.name: e for e in chart.events}
    if any(e.name.startswith(('RandoToast_', 'RandoBanner_', 'RandoPlayed_')) for e in chart.events):
        raise ValueError('GetPouchContent toasts already applied.')
    if any(name not in entries for name in (*POUCH_TOAST_ENTRIES, 'OpenRupeeUIIfNeed', 'CloseRupeeUIIfNeed')):
        raise ValueError('Unexpected GetPouchContent entry points.')

    expected_dialog_hops = (
        ('GetPouchContent', 'Event11', 'Event7', 'OpenGetWindow', 'Event82'),
        ('DisplayGetByActorName', 'Event15', 'Event14', 'OpenGetWindow', None),
        ('DisplayRutoGetByActorName', 'Event31', 'Event38', 'OpenGetWindowForRuto', None),
        ('PushToEmptyBottle', 'Event12', 'Event5', 'OpenGetWindow', 'Event3'),
        ('PushToSelectedBottle', 'Event20', 'Event75', 'OpenGetWindowForBottle', None),
    )
    for ep_name, head_name, win_name, sub_ep, tail_name in expected_dialog_hops:
        head, win = events.get(head_name), events.get(win_name)
        tail = events.get(tail_name) if tail_name is not None else None
        if (head is None or win is None or entries[ep_name].main_event.v is not head
                or _next_of(head) is not win or getattr(win.data, 'entry_point_name', None) != sub_ep
                or _next_of(win) is not tail):
            raise ValueError(f'Unexpected GetPouchContent chain in {ep_name}.')

    def add_toast_and_played(tag: str, after):
        toast = editor.action(f'RandoToast_{tag}', 'UISystemActor', 'EventTriggerRequestOpenPickUpWindow',
                              {'ActorName': Argument('ActorName')})
        banner = editor.action(f'RandoBanner_{tag}', 'UISystemActor', 'EventTriggerRequestOpenSimpleInfo',
                               {'Type': SIMPLE_INFO_TOAST_TYPE})
        played = editor.action(f'RandoPlayed_{tag}', 'PouchSystemActor', 'EventTriggerSetHavePlayedGetEvent', None)
        link(toast, banner)
        link(banner, played)
        link(played, after)
        return toast

    # Actor-named gets/displays: Event11/15/31 already set UI_MessageTargetActorName -> PickUpWindow + SimpleInfo + Played.
    link(events['Event11'], add_toast_and_played('GetPouchContent', events['Event82']))
    link(events['Event15'], add_toast_and_played('DisplayGet', None))
    link(events['Event31'], add_toast_and_played('DisplayRuto', None))

    # Bottle refills: Event12/20 already ran EventTriggerSetBottleForGetWindow -> SimpleInfo + Played -> Event3 / None.
    banner_empty = editor.action('RandoBanner_PushEmptyBottle', 'UISystemActor',
                                 'EventTriggerRequestOpenSimpleInfo', {'Type': SIMPLE_INFO_TOAST_TYPE})
    played_empty = editor.action('RandoPlayed_PushEmptyBottle', 'PouchSystemActor',
                                 'EventTriggerSetHavePlayedGetEvent', None)
    link(events['Event12'], banner_empty)
    link(banner_empty, played_empty)
    link(played_empty, events['Event3'])
    banner_sel = editor.action('RandoBanner_PushSelectedBottle', 'UISystemActor',
                               'EventTriggerRequestOpenSimpleInfo', {'Type': SIMPLE_INFO_TOAST_TYPE})
    played_sel = editor.action('RandoPlayed_PushSelectedBottle', 'PouchSystemActor',
                               'EventTriggerSetHavePlayedGetEvent', None)
    link(events['Event20'], banner_sel)
    link(banner_sel, played_sel)

    # CloseRupeeUIIfNeed: bypass 60-frame Event100 wait to the existing 1-frame Event61 -> Event81.
    rupee_sw, wait_60, wait_1 = events.get('Event99'), events.get('Event100'), events.get('Event61')
    if (rupee_sw is None or wait_60 is None or wait_1 is None
            or case_target(rupee_sw, 0) is not wait_60 or case_target(rupee_sw, 1) is not wait_1):
        raise ValueError('Unexpected CloseRupeeUIIfNeed wait branch.')
    rupee_sw.data.cases[0] = make_index(wait_1)

    for ep_name in POUCH_TOAST_ENTRIES:
        _sync_subflow_indices(chart, entries[ep_name])

    result, checked = editor.write('GetPouchContent toasts')
    c_events = {e.name: e for e in checked.flowchart.events}
    if (_next_of(c_events['Event82']) is not c_events['Event0']
            or _next_of(c_events['Event0']) is not c_events['Event83']
            or _next_of(c_events['Event83']) is not c_events['Event67']
            or case_target(c_events['Event67'], 0) is not c_events['Event68']
            or _next_of(c_events['RandoPlayed_PushEmptyBottle']) is not c_events['Event3']):
        raise ValueError('GetPouchContent pouch or autosave chain broken.')
    return result, {'flow': GET_POUCH_CONTENT_FLOW, 'entries': list(POUCH_TOAST_ENTRIES), 'rupee_wait_bypassed': 'Event100'}


def patch_action_guide_toasts(raw: bytes) -> tuple[bytes, dict]:
    """Sever vanilla ``Event44`` / ``Event88`` modal tutorial tails in ``ActionGuide``."""
    from evfl.util import make_index

    editor = FlowEditor(raw, 'ActionGuide')
    chart = editor.chart
    entries = {e.name: e for e in chart.entry_points}
    events = {e.name: e for e in chart.events}
    if any(name not in entries for name in (*GUIDE_ENTRIES, OCARINA_GUIDE_ENTRY)):
        raise ValueError('Unexpected ActionGuide entry points.')
    if any(t not in events for t in MODAL_GUIDE_TAILS):
        raise ValueError('Unexpected ActionGuide modal tail events.')

    incoming = {t: links_to(chart, events[t]) for t in MODAL_GUIDE_TAILS}
    if not any(incoming.values()):
        raise ValueError('ActionGuide toasts already applied.')

    severed: dict[str, list[dict]] = {t: [] for t in MODAL_GUIDE_TAILS}
    for tail_name in MODAL_GUIDE_TAILS:
        for owner, kind, key in incoming[tail_name]:
            if kind == 'nxt':
                owner.data.nxt = make_index(None)
                severed[tail_name].append({'owner': owner.name, 'kind': 'nxt', 'key': None})
            elif kind == 'case':
                del owner.data.cases[key]
                severed[tail_name].append({'owner': owner.name, 'kind': 'case', 'key': int(key)})
            elif kind == 'entry':
                noop = editor.switch(f'RandoToastNoop_{owner.name}', 'GameDataActor', 'EventQueryIsGameDataBool',
                                     {'GameDataName': NOOP_FLAG, 'Index': -1}, None, None)
                owner.main_event = make_index(noop)
                severed[tail_name].append({'owner': owner.name, 'kind': 'entry', 'key': noop.name})
            else:
                raise ValueError(f'Unexpected {kind} link to {tail_name}.')

    for ep_name in GUIDE_ENTRIES:
        _sync_subflow_indices(chart, entries[ep_name])

    result, checked = editor.write('ActionGuide toasts')
    c_chart = checked.flowchart
    c_entries = {e.name: e for e in c_chart.entry_points}
    c_events = {e.name: e for e in c_chart.events}
    for tail_name in MODAL_GUIDE_TAILS:
        if links_to(c_chart, c_events[tail_name]):
            raise ValueError(f'Residual link to {tail_name} in ActionGuide.')
    if c_entries[OCARINA_GUIDE_ENTRY].main_event.v is None:
        raise ValueError('OpenActionGuideSceenForOcarina broken.')
    return result, {'flow': ACTION_GUIDE_FLOW, 'guides': list(GUIDE_ENTRIES), 'severed': severed}
