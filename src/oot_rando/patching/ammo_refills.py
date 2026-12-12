"""Deku Seed / Arrow refill bag-leak guard and Deku Stick / Nut bundle bag-grant parity.

1. The engine's SmallBagActor parameter automatically grants Item_BulletBag_Small
   on Deku Seed refills and Item_Quiver_Small on Normal Arrow refills, both via
   embedded PouchContentParam files and via RSDB/PouchActorInfo. Clear those
   references so Bullet Bag / Quiver only appear when Link actually obtains or
   forges Slingshot / Bow (handled by ActionGuide/RandoProgressive,
   forging_adapter, and starting_pouch_items).
2. Conversely, vanilla Deku Stick / Nut pickups automatically unlock Link's base
   Stick/Nut pouch via ``SmallBagActor`` + ``IsAbleToGetBagIfGet=True``, whereas
   the shuffled bundle actors ``Item_DekuStickBundle_Small`` and
   ``TBox_DekuNutBundle`` omitted those fields. Populate them so picking up a
   shuffled Deku Stick or Deku Nut bundle always unlocks the base bag + ammo.
"""
import copy
import uuid

from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_resources import sarc
from oot_rando.patching.soul_adapter import RSDB_FILES

TABLE = RSDB_FILES['PouchActorInfo']
GLOBAL_AI_PACK = 'Pack/AI.Global.Product.111.pack.zs'
POUCH_EVENT_AINB = 'AI/PouchContent.event.root.ainb'
STICK_EXPANSION_ACTORS = (
    'Item_DekuStick',
    'Item_DekuStickBundle_Small',
    'Shop_DekuStickBundle_Medium',
    'Shop_DekuStick',
    'Obj_DekuStick',
    'Obj_DekuStick_GS',
    'Obj_RandoDrop_Item_DekuStickBundle_Small',
    'Obj_Rando_Item_DekuStickBundle_Small',
)
NUT_EXPANSION_ACTORS = (
    'Item_DekuNut',
    'TBox_DekuNutBundle',
    'Shop_DekuNutBundle_01',
    'Shop_DekuNutBundle_02',
    'Obj_DekuNut',
    'Obj_DekuNut_GS',
    'Pouch_DekuNut',
    'Obj_RandoDrop_TBox_DekuNutBundle',
    'Obj_Rando_TBox_DekuNutBundle',
)
BAG_ACTORS = frozenset((
    'Work/Actor/Item_BulletBag_Small.engine__actor__ActorParam.gyml',
    'Work/Actor/Item_Quiver_Small.engine__actor__ActorParam.gyml',
))
POUCH_PATHS = (
    'Component/PouchContentParam/Item_DekuSeed.game__component__PouchContentParam.bgyml',
    'Component/PouchContentParam/ArrowDefault.game__component__PouchContentParam.bgyml',
)
STICK_BAG_ACTOR = 'Work/Actor/Item_StickBag_Small.engine__actor__ActorParam.gyml'
NUT_BAG_ACTOR = 'Work/Actor/Item_NutBag_Small.engine__actor__ActorParam.gyml'
STICK_BUNDLE_TARGET = 'Work/Actor/Item_DekuStick.engine__actor__ActorParam.gyml'
NUT_BUNDLE_TARGET = 'Work/Actor/Item_DekuNut.engine__actor__ActorParam.gyml'
BUNDLE_BAG_BY_BUNDLE_ACTOR = {
    STICK_BUNDLE_TARGET: STICK_BAG_ACTOR,
    NUT_BUNDLE_TARGET: NUT_BAG_ACTOR,
}
BUNDLE_BAG_POUCH_PATHS = {
    'Component/PouchContentParam/Item_DekuStickBundle_Small.game__component__PouchContentParam.bgyml': STICK_BAG_ACTOR,
    'Component/PouchContentParam/Shop_DekuStickBundle_Medium.game__component__PouchContentParam.bgyml': STICK_BAG_ACTOR,
    'Component/PouchContentParam/DekuNutBundle_x3.game__component__PouchContentParam.bgyml': NUT_BAG_ACTOR,
    'Component/PouchContentParam/DekuNutBundle_x5.game__component__PouchContentParam.bgyml': NUT_BAG_ACTOR,
    'Component/PouchContentParam/DekuNutBundle_x10.game__component__PouchContentParam.bgyml': NUT_BAG_ACTOR,
}
BUNDLE_BAG_PARENT_REFS = {
    'Work/' + p.replace('.bgyml', '.gyml'): bag for p, bag in BUNDLE_BAG_POUCH_PATHS.items()
}
OBJ_DEKU_NUT_POUCH_PATH = 'Component/PouchContentParam/Obj_DekuNut.game__component__PouchContentParam.bgyml'
OBJ_DEKU_NUT_PACKS = frozenset((
    'Pack/Actor/Obj_DekuNut.pack.zs',
    'Pack/Actor/Pouch_DekuNut.pack.zs',
))
BUNDLE_BAG_RSDB_ROWS = {
    'Item_DekuStickBundle_Small': STICK_BAG_ACTOR,
    'Shop_DekuStickBundle_Medium': STICK_BAG_ACTOR,
    'TBox_DekuNutBundle': NUT_BAG_ACTOR,
    'Shop_DekuNutBundle_01': NUT_BAG_ACTOR,
    'Shop_DekuNutBundle_02': NUT_BAG_ACTOR,
    'Obj_DekuNut': NUT_BAG_ACTOR,
    'Pouch_DekuNut': NUT_BAG_ACTOR,
}
BUNDLE_BAG_NATIVE_PACKS = tuple(f'Pack/Actor/{actor}.pack.zs' for actor in (
    'Item_DekuStickBundle_Small',
    'Shop_DekuStickBundle_Medium',
    'TBox_DekuNutBundle',
    'Shop_DekuNutBundle_01',
    'Shop_DekuNutBundle_02',
    'Obj_DekuNut',
    'Pouch_DekuNut',
))
# Exhaustively checked against the supported game's actor packs (see tests).
NATIVE_PACKS = tuple(sorted(set(BUNDLE_BAG_NATIVE_PACKS) | {
    f'Pack/Actor/{actor}.pack.zs' for actor in (
        'Item_Arrow_Normal',
        'Item_DekuSeed',
        'NormalArrow',
        'Obj_DekuSeed',
        'Pouch_Arrow_Normal',
        'Pouch_Range_BowAndArrow_Normal',
    )
}))


def patch_pack(raw, *, pack_path=None):
    """Return (SARC bytes, changed pouch paths), including for derived packs."""
    files = dict(sarc(raw))
    changed = []
    for path in POUCH_PATHS:
        if path not in files:
            continue
        document = byml_codec.load(files[path])
        value = document['root'].get('SmallBagActor', '')
        if not value:
            continue
        if value not in BAG_ACTORS:
            raise ValueError('Unexpected ammo refill bag actor: ' + path)
        document['root']['SmallBagActor'] = ''
        files[path] = byml_codec.dump(document)
        changed.append(path)
    for path in sorted(files):
        if not path.startswith('Component/PouchContentParam/') or not path.endswith('.game__component__PouchContentParam.bgyml'):
            continue
        want_bag = BUNDLE_BAG_POUCH_PATHS.get(path)
        document = None
        if want_bag is None and path == OBJ_DEKU_NUT_POUCH_PATH and pack_path in OBJ_DEKU_NUT_PACKS:
            want_bag = NUT_BAG_ACTOR
        if want_bag is None:
            document = byml_codec.load(files[path])
            root = document['root']
            want_bag = (
                BUNDLE_BAG_BY_BUNDLE_ACTOR.get(root.get('BundleActor', ''))
                or BUNDLE_BAG_PARENT_REFS.get(root.get('$parent', ''))
            )
        if want_bag is None:
            continue
        if document is None:
            document = byml_codec.load(files[path])
        root = document['root']
        if root.get('SmallBagActor') == want_bag and root.get('IsAbleToGetBagIfGet') is True:
            continue
        root['SmallBagActor'] = want_bag
        root['IsAbleToGetBagIfGet'] = True
        files[path] = byml_codec.dump(document)
        changed.append(path)
    return (byml_codec.build_sarc(files) if changed else raw), changed


def patch_table(raw):
    """Clear SmallBagActor on Bullet/Quiver refills and ensure Stick/Nut bundles award base bags."""
    document = byml_codec.load(raw)
    changed = False
    for row in document['root']:
        if row.get('SmallBagActor', '') in BAG_ACTORS:
            row['SmallBagActor'] = ''
            changed = True
        want_bag = (
            BUNDLE_BAG_RSDB_ROWS.get(row.get('__RowId', ''))
            or BUNDLE_BAG_BY_BUNDLE_ACTOR.get(row.get('BundleActor', ''))
        )
        if want_bag and (row.get('SmallBagActor') != want_bag or row.get('IsAbleToGetBagIfGet') is not True):
            row['SmallBagActor'] = want_bag
            row['IsAbleToGetBagIfGet'] = True
            changed = True
    return byml_codec.dump(document) if changed else raw


def _ainb_default(name, value):
    return {'Name': name, 'Default Value': value, 'Node Index': -1, 'Output Index': 0, 'Flags': ['Uses Default']}


def _stable_guid(text):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'oot-randomizer/' + text))


def expansion_kind_for_canonical(canonical):
    """Return ``'stick'`` or ``'nut'`` if ``canonical`` should unlock base Stick/Nut bag on first pickup."""
    c = str(canonical or '')
    if c in ('Item_DekuStick', 'Obj_DekuStick', 'Shop_DekuStick') or c.startswith(('Item_DekuStickBundle_', 'Shop_DekuStickBundle_')):
        return 'stick'
    if c in ('Item_DekuNut', 'Obj_DekuNut', 'Pouch_DekuNut', 'TBox_DekuNutBundle') or c.startswith('Shop_DekuNutBundle_'):
        return 'nut'
    return None


def patch_expansion_ainb(ainb_raw, *, seed_tag='global', direct_kind=None):
    """Patch ``EventTriggerGetFirstExpansionMaxNumActor`` in a ``PouchContent`` event AINB.

    Vanilla Node 70 only matches literal ``'Item_DekuStick'`` / ``'Item_DekuNut'`` on
    ``QueryGenericGetActorName(OwnActorLink)`` and checks ``IsGet.<OwnActorName>``, so
    ``Item_DekuStickBundle_Small``, ``TBox_DekuNutBundle``, ``Obj_RandoOnce_*``, and
    ``*_GS`` drops fall through to ``OneshotDoNothing`` and fail to grant the base
    Stick/Nut bag. Guard against all 3 bag tiers (Small/Medium/Large) so an already
    upgraded or forged Medium/Large bag is never downgraded to Small.
    """
    import ainb

    doc = copy.deepcopy(ainb.AINB.from_binary(ainb_raw).as_dict())
    nodes = doc['Nodes']
    entries = [n for n in nodes if n.get('Name') == 'EventTriggerGetFirstExpansionMaxNumActor']
    if len(entries) != 1:
        raise ValueError('Missing EventTriggerGetFirstExpansionMaxNumActor in PouchContent event AINB.')
    entry = entries[0]
    stick_guard_guid = _stable_guid(f'{seed_tag}/stick-bag-guard/sel-0')
    if any(n.get('GUID') == stick_guard_guid for n in nodes):
        return ainb_raw, False
    sel_idx = entry['Plugs']['Child'][0]['Node Index']
    sel = nodes[sel_idx]
    if sel.get('Node Type') != 'Element_StringSelector':
        raise ValueError('Unexpected selector under EventTriggerGetFirstExpansionMaxNumActor.')

    stick_grant = next(
        n['Node Index'] for n in nodes
        if n.get('Name') == 'OneShotAddOrRemovePouchContent'
        and any(p.get('Default Value') == STICK_BAG_ACTOR
                for p in n.get('Parameters', {}).get('Inputs', {}).get('String', ()))
    )
    nut_grant = next(
        n['Node Index'] for n in nodes
        if n.get('Name') == 'OneShotAddOrRemovePouchContent'
        and any(p.get('Default Value') == NUT_BAG_ACTOR
                for p in n.get('Parameters', {}).get('Inputs', {}).get('String', ()))
    )
    noop = next(p['Node Index'] for p in sel['Plugs']['Child'] if p.get('Is Default') is True)
    q_tpl = next(n for n in nodes if n.get('Name') == 'QueryGetNonStructGameDataBool')
    b_tpl = next(n for n in nodes if n.get('Node Type') == 'Element_BoolSelector')

    def build_bag_guard(tag, bag_flags, grant_idx):
        nxt_false = grant_idx
        for tier_idx, flag_name in reversed(list(enumerate(bag_flags))):
            q_i = len(nodes)
            q = copy.deepcopy(q_tpl)
            q.update({'Node Index': q_i, 'GUID': _stable_guid(f'{seed_tag}/{tag}/q-{tier_idx}'), 'Queries': [], 'Plugs': {}})
            q['Parameters']['Inputs']['String'] = [_ainb_default('GameDataFullName', flag_name)]
            nodes.append(q)
            s_i = len(nodes)
            s = copy.deepcopy(b_tpl)
            s.update({'Node Index': s_i, 'GUID': _stable_guid(f'{seed_tag}/{tag}/sel-{tier_idx}'),
                      'Queries': [q_i], 'Attachments': [], 'Flags': [], 'XLink Actions': []})
            s['Parameters'] = {'Inputs': {'Bool': [{'Name': 'Input', 'Default Value': False,
                                                    'Node Index': q_i, 'Output Index': 0, 'Flags': []}]},
                               'Outputs': {}}
            s['Plugs'] = {
                'Generic': [{'Node Index': q_i, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
                'Child': [{'Node Index': noop, 'Name': 'True'}, {'Node Index': nxt_false, 'Name': 'False'}],
            }
            nodes.append(s)
            nxt_false = s_i
        return nxt_false

    stick_head = build_bag_guard(
        'stick-bag-guard',
        ('IsGet.Item_StickBag_Small', 'IsGet.Item_StickBag_Medium', 'IsGet.Item_StickBag_Large'),
        stick_grant,
    )
    nut_head = build_bag_guard(
        'nut-bag-guard',
        ('IsGet.Item_NutBag_Small', 'IsGet.Item_NutBag_Medium', 'IsGet.Item_NutBag_Large'),
        nut_grant,
    )

    if direct_kind == 'stick':
        entry['Plugs']['Child'][0]['Node Index'] = stick_head
    elif direct_kind == 'nut':
        entry['Plugs']['Child'][0]['Node Index'] = nut_head
    else:
        kept = [
            p for p in sel['Plugs']['Child']
            if not p.get('Is Default')
            and p.get('Condition') not in (*STICK_EXPANSION_ACTORS, *NUT_EXPANSION_ACTORS)
        ]
        for act in STICK_EXPANSION_ACTORS:
            kept.append({'Node Index': stick_head, 'Name': '', 'Condition': act})
        for act in NUT_EXPANSION_ACTORS:
            kept.append({'Node Index': nut_head, 'Name': '', 'Condition': act})
        kept.append({'Node Index': noop, 'Name': '', 'Is Default': True})
        sel['Plugs']['Child'] = kept

    out = ainb.AINB.from_dict(doc).to_binary()
    if ainb.AINB.from_binary(out).as_dict() != doc:
        raise ValueError('Patched PouchContent expansion AINB failed readback.')
    return out, True


def patch_global_ai_pack(raw):
    """Patch ``AI/PouchContent.event.root.ainb`` inside ``Pack/AI.Global.Product.111.pack.zs``."""
    files = dict(sarc(raw))
    if POUCH_EVENT_AINB not in files:
        return raw, []
    patched_ainb, changed = patch_expansion_ainb(files[POUCH_EVENT_AINB], seed_tag='global')
    if not changed:
        return raw, []
    files[POUCH_EVENT_AINB] = patched_ainb
    return byml_codec.build_sarc(files), [POUCH_EVENT_AINB]


def apply(existing, generated, read_raw):
    """Compose native packs, derived packs, global PouchContent event AI, and RSDB PouchActorInfo."""
    records = {}
    paths = set(NATIVE_PACKS) | {p for p in existing if p.startswith('Pack/Actor/')}
    for path in sorted(paths):
        raw = existing[path] if path in existing else read_raw(path)
        patched, changed = patch_pack(raw, pack_path=path)
        if changed:
            existing[path] = patched
            records[path] = changed
    for path, (raw, template) in list(generated.items()):
        if path.startswith('Pack/Actor/'):
            patched, changed = patch_pack(raw, pack_path=path)
            if changed:
                generated[path] = patched, template
                records[path] = changed
    try:
        global_ai_raw = existing[GLOBAL_AI_PACK] if GLOBAL_AI_PACK in existing else read_raw(GLOBAL_AI_PACK)
    except KeyError:
        global_ai_raw = None
    if global_ai_raw is not None:
        patched_ai, changed_ai = patch_global_ai_pack(global_ai_raw)
        if changed_ai:
            existing[GLOBAL_AI_PACK] = patched_ai
            records[GLOBAL_AI_PACK] = changed_ai
    table_raw = existing[TABLE] if TABLE in existing else read_raw(TABLE)
    patched_table = patch_table(table_raw)
    if patched_table != table_raw:
        existing[TABLE] = patched_table
        records[TABLE] = ['SmallBagActor']
    return records
