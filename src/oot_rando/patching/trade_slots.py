"""Separate Child and Adult trade items into distinct item-menu slots.

In vanilla ``PouchTable.game__ui__PouchTable.bgyml``, all 14 trade items share a
single menu button (``Pa_ItemIcon_23``) in fixed priority order with
``Item_ClaimCheck`` first and ``Item_ZeldaLetter``, ``Item_AlarmCucco``,
``Item_WeirdEgg`` last.  Whenever Link holds any Adult trade item (for example
buying Claim Check as Child under ``adult_trade='reduced'`` or ``'shuffle'``),
it hides every Child trade item in ``Pa_ItemIcon_23``, softlocking Hyrule Castle
(waking Talon with the Cucco) and the Kakariko Gate (showing Zelda's Letter).
Even within Child trade alone, ``Item_ZeldaLetter`` sat above
``Item_AlarmCucco`` and ``Item_WeirdEgg``, hiding the egg/cucco if Zelda's
Letter was acquired first.

This patch keeps all 11 Adult trade items in ``Pa_ItemIcon_23`` (preserving its
``SpecialDeal: 'SwordBigGoronChallenge'`` timer handling) and moves the 3 Child
trade items into ``Pa_ItemIcon_24`` ahead of ``Pouch_Amiibo``, ordered
temporary-first (``Item_AlarmCucco`` -> ``Item_WeirdEgg`` ->
``Item_ZeldaLetter``).  Combined with D-pad Right double-tap cycling in
``gear_cycle.py``, every owned Child or Adult trade item remains accessible.
"""
from oot_rando.formats import byml_codec as byml

UI = 'UI/Pouch/PouchTable/PouchTable.game__ui__PouchTable.bgyml'
ADULT_SLOT = 'Pa_ItemIcon_23'
CHILD_SLOT = 'Pa_ItemIcon_24'
CHILD_TRADE_ACTORS = ('Item_AlarmCucco', 'Item_WeirdEgg', 'Item_ZeldaLetter')
ADULT_TRADE_ACTORS = (
    'Item_ClaimCheck',
    'Item_EyeDrop',
    'Item_EyeballFrog',
    'Item_Prescription',
    'Item_BrokenSword',
    'Item_PoacherSaw',
    'Item_OddPowder',
    'Item_OddMushroom',
    'Item_CojiroCucco',
    'Item_PocketCucco',
    'Item_PocketEgg',
)


def patch_ui(raw):
    """Split Child trade items into ``Pa_ItemIcon_24`` above ``Pouch_Amiibo``.

    Idempotent and order-independent with ``elemental_arrows.patch_ui``.
    """
    doc = byml.load(raw)
    slots = {slot.get('BtnName'): slot for slot in doc['root']['ItemArray']}
    adult_slot = slots.get(ADULT_SLOT)
    child_slot = slots.get(CHILD_SLOT)
    if adult_slot is None or child_slot is None:
        raise ValueError(f'Missing expected trade/amiibo slots ({ADULT_SLOT}, {CHILD_SLOT}).')

    child_set = set(CHILD_TRADE_ACTORS)
    child_rows = {}
    adult_kept = []
    for row in adult_slot['Actor']:
        actor = row.get('ActorShort')
        if actor in child_set:
            child_rows[actor] = row
        else:
            adult_kept.append(row)

    child_tail = []
    for row in child_slot['Actor']:
        actor = row.get('ActorShort')
        if actor in child_set:
            child_rows.setdefault(actor, row)
        else:
            child_tail.append(row)

    missing_child = [a for a in CHILD_TRADE_ACTORS if a not in child_rows]
    if missing_child:
        raise ValueError(f'Missing child trade entries in PouchTable: {missing_child}')

    present_adult = {row.get('ActorShort') for row in adult_kept}
    missing_adult = [a for a in ADULT_TRADE_ACTORS if a not in present_adult]
    if missing_adult:
        raise ValueError(f'Missing adult trade entries in {ADULT_SLOT}: {missing_adult}')

    adult_slot['Actor'] = adult_kept
    child_slot['Actor'] = [child_rows[a] for a in CHILD_TRADE_ACTORS] + child_tail
    return byml.dump(doc)


def resource_fixes():
    return ((UI, patch_ui),)
