"""Deku Seed and Normal Arrow refills must never award a Bullet Bag or Quiver.

The engine's SmallBagActor parameter automatically grants Item_BulletBag_Small
on Deku Seed refills and Item_Quiver_Small on Normal Arrow refills, both via
embedded PouchContentParam files and via RSDB/PouchActorInfo. Clear those
references so Bullet Bag / Quiver only appear when Link actually obtains or
forges Slingshot / Bow (handled by ActionGuide/RandoProgressive,
forging_adapter, and starting_pouch_items).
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
# Exhaustively checked against the supported game's actor packs (see tests).
NATIVE_PACKS = tuple(f'Pack/Actor/{actor}.pack.zs' for actor in (
    'Item_Arrow_Normal',
    'Item_DekuSeed',
    'NormalArrow',
    'Obj_DekuSeed',
    'Pouch_Arrow_Normal',
    'Pouch_Range_BowAndArrow_Normal',
))


def patch_pack(raw):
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
    return (byml_codec.build_sarc(files) if changed else raw), changed


def patch_table(raw):
    """Clear SmallBagActor on PouchActorInfo rows that award Bullet Bag or Quiver."""
    document = byml_codec.load(raw)
    changed = False
    for row in document['root']:
        if row.get('SmallBagActor', '') in BAG_ACTORS:
            row['SmallBagActor'] = ''
            changed = True
    return byml_codec.dump(document) if changed else raw


def apply(existing, generated, read_raw):
    """Compose native packs, derived packs, and RSDB PouchActorInfo."""
    records = {}
    paths = set(NATIVE_PACKS) | {p for p in existing if p.startswith('Pack/Actor/')}
    for path in sorted(paths):
        raw = existing[path] if path in existing else read_raw(path)
        patched, changed = patch_pack(raw)
        if changed:
            existing[path] = patched
            records[path] = changed
    for path, (raw, template) in list(generated.items()):
        if path.startswith('Pack/Actor/'):
            patched, changed = patch_pack(raw)
            if changed:
                generated[path] = patched, template
                records[path] = changed
    table_raw = existing[TABLE] if TABLE in existing else read_raw(TABLE)
    patched_table = patch_table(table_raw)
    if patched_table != table_raw:
        existing[TABLE] = patched_table
        records[TABLE] = ['SmallBagActor']
    return records
