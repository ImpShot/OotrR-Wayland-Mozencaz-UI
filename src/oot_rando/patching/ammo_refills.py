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
from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_resources import sarc
from oot_rando.patching.soul_adapter import RSDB_FILES

TABLE = RSDB_FILES['PouchActorInfo']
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


def apply(existing, generated, read_raw):
    """Compose native packs, derived packs, and RSDB PouchActorInfo."""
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
    table_raw = existing[TABLE] if TABLE in existing else read_raw(TABLE)
    patched_table = patch_table(table_raw)
    if patched_table != table_raw:
        existing[TABLE] = patched_table
        records[TABLE] = ['SmallBagActor']
    return records
