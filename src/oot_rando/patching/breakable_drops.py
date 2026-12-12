"""Ensure all breakable reward containers drop their item across every lethal break reason.

In Switch 2 Ocarina of Time, ``DeathComponent::onDeath`` only calls
``DropComponent::dropFromDeath`` when the active ``DeathReasonProcedures`` cell sets
``IsDropItem: True``. In vanilla ``Default_game__death__DeathReasonProcedures`` and its
container children (``ScrubBusiness`` for pots, ``Obj_BrokenBox_A_03`` for small crates,
``CrackObjectCommon`` for bombable rocks, and ``Default_AlwaysRespawn``), only
``LifeDepleted``, ``Exploded``, ``Burned``, and ``Frozen`` set ``IsDropItem: True``.

When Link slashes or smashes a pot, crate, bush, rock, or beehive tucked against a wall
or corner (such as the three Hyrule Back Alley pots or Kokiri Forest wall pots), the engine
can resolve the break through ``PhysicsKinematicCollision``, ``AI`` (enabled in
``ScrubBusiness``), ``SideCrushed``, or ``UpperCrushed`` with ``DeathProcedure = 321054246``
(shatter) and ``IsDropItem = False``. Worse, ``DeathComponent::finalizeDeath`` explicitly
sets the actor's ``Bool64bitKey`` respawn flag when ``!IsDropItem && (DeathProcedure & ~1) == 2``,
permanently shattering the container for the current room load while spawning zero drop and
leaving ``Rando.Check.<hex>`` unset.

Fix:
1. Patch the container-specific standalone ``DeathReasonProcedures`` tables
   (``ScrubBusiness``, ``Obj_BrokenBox_A_03``, ``CrackObjectCommon``) in place so every
   non-ignored lethal break reason sets ``IsDropItem: True`` (leaving ``PickedUp``,
   ``Unequiped``, ``AutoPlacementMgr``, and ``LifeCondition`` untouched).
2. Emit dedicated ``RandoBreakable_Default`` and ``RandoBreakable_AlwaysRespawn`` child
   ``DeathReasonProcedures`` tables (leaving shared ``Default`` and ``Default_AlwaysRespawn``
   untouched for enemies, animals, equipment, and minigame targets) and repoint all
   breakable container packs (both vanilla and ``Obj_RandoSource_*`` clones) that use
   ``Default`` or ``Default_AlwaysRespawn`` to those child tables.
"""
import copy

from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_resources import sarc
from oot_rando.game.item_forms import pack_path, resolve_components
from oot_rando.game.randomizer_categories import candidate_category
from oot_rando.patching.soul_adapter import RSDB_FILES

BREAKABLE_CATEGORIES = frozenset(('pots', 'bushes', 'crates', 'rocks', 'beehives'))

TABLE_TYPE = 'Work/System/CombinationDataTable/game__death__DeathReasonProcedures.pp__CombinationDataTable.gyml'
CELL_TYPE = 'game__death__DeathReasonProceduresCell'

DEFAULT_DEATH_PROC_PATH = (
    'System/CombinationDataTableData/'
    'Default_game__death__DeathReasonProcedures.pp__CombinationDataTableData.bgyml'
)
ALWAYS_RESPAWN_DEATH_PROC_PATH = (
    'System/CombinationDataTableData/'
    'Default_AlwaysRespawn_game__death__DeathReasonProcedures.pp__CombinationDataTableData.bgyml'
)
SCRUB_BUSINESS_DEATH_PROC_PATH = (
    'System/CombinationDataTableData/'
    'ScrubBusiness_game__death__DeathReasonProcedures.pp__CombinationDataTableData.bgyml'
)
BROKEN_BOX_03_DEATH_PROC_PATH = (
    'System/CombinationDataTableData/'
    'Obj_BrokenBox_A_03_game__death__DeathReasonProcedures.pp__CombinationDataTableData.bgyml'
)
CRACK_OBJECT_DEATH_PROC_PATH = (
    'System/CombinationDataTableData/'
    'CrackObjectCommon_game__death__DeathReasonProcedures.pp__CombinationDataTableData.bgyml'
)

RANDO_DEFAULT_DEATH_PROC_PATH = (
    'System/CombinationDataTableData/'
    'RandoBreakable_Default_game__death__DeathReasonProcedures.pp__CombinationDataTableData.bgyml'
)
RANDO_ALWAYS_RESPAWN_DEATH_PROC_PATH = (
    'System/CombinationDataTableData/'
    'RandoBreakable_AlwaysRespawn_game__death__DeathReasonProcedures.pp__CombinationDataTableData.bgyml'
)


def _work_gyml(romfs_bgyml_path):
    return 'Work/' + romfs_bgyml_path[:-len('.bgyml')] + '.gyml'


DEFAULT_WORK = _work_gyml(DEFAULT_DEATH_PROC_PATH)
ALWAYS_RESPAWN_WORK = _work_gyml(ALWAYS_RESPAWN_DEATH_PROC_PATH)
SCRUB_BUSINESS_WORK = _work_gyml(SCRUB_BUSINESS_DEATH_PROC_PATH)
BROKEN_BOX_03_WORK = _work_gyml(BROKEN_BOX_03_DEATH_PROC_PATH)
CRACK_OBJECT_WORK = _work_gyml(CRACK_OBJECT_DEATH_PROC_PATH)
RANDO_DEFAULT_WORK = _work_gyml(RANDO_DEFAULT_DEATH_PROC_PATH)
RANDO_ALWAYS_RESPAWN_WORK = _work_gyml(RANDO_ALWAYS_RESPAWN_DEATH_PROC_PATH)

PATCHED_STANDALONE_TABLES = (
    SCRUB_BUSINESS_DEATH_PROC_PATH,
    BROKEN_BOX_03_DEATH_PROC_PATH,
    CRACK_OBJECT_DEATH_PROC_PATH,
)
DIRECTLY_PATCHED_WORKS = frozenset((
    SCRUB_BUSINESS_WORK,
    BROKEN_BOX_03_WORK,
    CRACK_OBJECT_WORK,
    RANDO_DEFAULT_WORK,
    RANDO_ALWAYS_RESPAWN_WORK,
))

# Lethal break reasons that can destroy a breakable container without setting IsDropItem in vanilla.
# PickedUp, Unequiped, AutoPlacementMgr, and LifeCondition are intentionally excluded so lifting
# or despawning a container never spawns a drop.
LETHAL_DROP_CELLS = (
    'LifeDepleted___Data',
    'Exploded___Data',
    'Burned___Data',
    'Frozen___Data',
    'AI___Data',
    'PhysicsKinematicCollision___Data',
    'SideCrushed___Data',
    'UpperCrushed___Data',
    'FallIntoAbyss___Data',
    'Eaten___Data',
)

NON_DROP_CELLS = frozenset((
    'PickedUp___Data',
    'Unequiped___Data',
    'AutoPlacementMgr___Data',
    'LifeCondition___Data',
))

# Native breakable container packs whose DeathParam resolves to shared Default or Default_AlwaysRespawn.
NATIVE_REPOINT_ACTORS = (
    'Land_kokiri_Plant_A_02_DropFixed_03',
    'Obj_BrokenBox_A_01',
    'Obj_BrokenBox_A_01_Dream',
    'Obj_BrokenBox_A_02',
    'Obj_BrokenBox_A_06',
    'Obj_Kokiri_Beehive_A_01',
    'Obj_LiftRock_A_01',
    'Obj_LiftRock_A_02',
    'Obj_LiftRock_A_03',
    'Obj_LiftRock_B_01',
    'Obj_LiftRock_C_01',
    'Obj_LiftRock_C_05',
    'Obj_Plant_Grass_A_01',
    'Obj_Plant_Grass_A_01_Respawn',
    'Obj_Plant_Grass_A_03',
    'Obj_Plant_Grass_A_04',
    'Obj_Pot_A_02_Respawn',
    'Obj_Pot_A_05_Respawn',
    'Obj_Pot_A_07_Respawn',
    'Obj_Pot_A_08_Respawn',
)
NATIVE_PACKS = tuple(f'Pack/Actor/{actor}.pack.zs' for actor in NATIVE_REPOINT_ACTORS)
ACTOR_INFO_TABLE = RSDB_FILES['ActorInfo']
HEAP_HEADROOM = 0x8000


def merge_cells(*roots):
    """Merge ``CellList`` dictionaries along a ``$parent`` chain (later child overrides earlier parent)."""
    merged = {}
    for root in roots:
        for key, cell in (root.get('CellList') or {}).items():
            cur = merged.setdefault(key, {})
            cur.update(copy.deepcopy(cell))
    return merged


def patch_death_procedures(raw, *parent_roots):
    """Ensure every non-ignored lethal break cell in ``raw`` resolves to ``IsDropItem: True``."""
    document = byml_codec.load(raw)
    root = document['root']
    cells = root.setdefault('CellList', {})
    resolved = merge_cells(*parent_roots, root)
    changed = False
    for cell_key in LETHAL_DROP_CELLS:
        eff = resolved.get(cell_key)
        if not eff or eff.get('IsIgnoreThisDeathReason') is True:
            continue
        if eff.get('IsDropItem') is True and cells.get(cell_key, {}).get('IsDropItem') is True:
            continue
        if cell_key in cells:
            if cells[cell_key].get('IsDropItem') is not True:
                cells[cell_key]['IsDropItem'] = True
                changed = True
        elif eff.get('IsDropItem') is not True:
            cells[cell_key] = {'$type': CELL_TYPE, 'IsDropItem': True}
            changed = True
    return byml_codec.dump(document) if changed else raw


def build_child_death_procedures(parent_work, *parent_roots):
    """Create a child ``DeathReasonProcedures`` BYML setting ``IsDropItem: True`` on non-ignored lethal cells."""
    resolved = merge_cells(*parent_roots)
    cell_list = {}
    for cell_key in LETHAL_DROP_CELLS:
        eff = resolved.get(cell_key)
        if not eff or eff.get('IsIgnoreThisDeathReason') is True:
            continue
        if eff.get('IsDropItem') is not True:
            cell_list[cell_key] = {'$type': CELL_TYPE, 'IsDropItem': True}
    doc = {
        'endian': '<',
        'version': 7,
        'root': {
            '$parent': parent_work,
            'CellList': cell_list,
            'TableType': TABLE_TYPE,
        },
    }
    return byml_codec.dump(doc)


def _merged_pack_bgyml(files, ref):
    chain = []
    cur = ref
    while cur:
        inner = pack_path(cur)
        if not inner or inner not in files:
            break
        root = byml_codec.load(files[inner])['root']
        chain.append(root)
        cur = root.get('$parent') if isinstance(root, dict) else None
    merged = {}
    for root in reversed(chain):
        if isinstance(root, dict):
            merged.update({k: copy.deepcopy(v) for k, v in root.items() if k != '$parent'})
    return merged


def _base_actor_of(files, actor):
    actor_param = f'Actor/{actor}.engine__actor__ActorParam.bgyml'
    if actor_param not in files:
        return actor
    cur = actor
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        if not cur.startswith('Obj_RandoSource_'):
            return cur
        ap_path = f'Actor/{cur}.engine__actor__ActorParam.bgyml'
        if ap_path not in files:
            return cur
        parent = byml_codec.load(files[ap_path])['root'].get('$parent', '')
        inner = pack_path(parent) if isinstance(parent, str) else None
        if not inner or not inner.startswith('Actor/') or not inner.endswith('.engine__actor__ActorParam.bgyml'):
            return cur
        cur = inner[len('Actor/'):-len('.engine__actor__ActorParam.bgyml')]
    return actor


def patch_pack(raw, pack_actor=None):
    """Repoint a breakable container pack's ``DeathRef`` from shared ``Default`` / ``Default_AlwaysRespawn``
    to ``RandoBreakable_Default`` / ``RandoBreakable_AlwaysRespawn``.

    Returns ``(sarc_bytes, changed_death_param_path_or_None)``. Idempotent on already-patched packs.
    """
    files = dict(sarc(raw))
    actor = pack_actor
    if actor is None:
        actor_params = [
            k[len('Actor/'):-len('.engine__actor__ActorParam.bgyml')]
            for k in files
            if k.startswith('Actor/') and k.endswith('.engine__actor__ActorParam.bgyml')
        ]
        if len(actor_params) == 1:
            actor = actor_params[0]
        else:
            rando_sources = [a for a in actor_params if a.startswith('Obj_RandoSource_')]
            actor = rando_sources[0] if len(rando_sources) == 1 else None
    if not actor or f'Actor/{actor}.engine__actor__ActorParam.bgyml' not in files:
        return raw, None
    base_actor = _base_actor_of(files, actor)
    if candidate_category({'Gyaml': base_actor}) not in BREAKABLE_CATEGORIES:
        return raw, None
    components = resolve_components(files, actor, byml_codec)
    death_ref = components.get('DeathRef')
    if not death_ref:
        return raw, None
    death_inner = pack_path(death_ref)
    if not death_inner:
        return raw, None
    default_dp_inner = 'Component/DeathParam/Default.game__component__DeathParam.bgyml'
    if death_inner not in files and death_inner != default_dp_inner:
        return raw, None
    merged_dp = _merged_pack_bgyml(files, death_ref)
    current_proc = merged_dp.get('DeathProcedures')
    if current_proc in DIRECTLY_PATCHED_WORKS:
        return raw, None
    if current_proc is None or current_proc == DEFAULT_WORK:
        target_work = RANDO_DEFAULT_WORK
    elif current_proc == ALWAYS_RESPAWN_WORK:
        target_work = RANDO_ALWAYS_RESPAWN_WORK
    else:
        return raw, None

    custom_dp_path = f'Component/DeathParam/{actor}_RandoBreakable.game__component__DeathParam.bgyml'
    parent_work = 'Work/' + death_inner[:-len('.bgyml')] + '.gyml'
    files[custom_dp_path] = byml_codec.dump({
        'endian': '<',
        'version': 7,
        'root': {
            '$parent': parent_work,
            'DeathProcedures': target_work,
        },
    })
    actor_param_path = f'Actor/{actor}.engine__actor__ActorParam.bgyml'
    actor_doc = byml_codec.load(files[actor_param_path])
    actor_doc['root'].setdefault('Components', {})['DeathRef'] = '?' + custom_dp_path
    files[actor_param_path] = byml_codec.dump(actor_doc)
    return byml_codec.build_sarc(files), custom_dp_path


def patch_actor_info_heap(raw, actors=NATIVE_REPOINT_ACTORS):
    """Ensure native repointed breakable actors retain generous ``InstanceHeapSize`` headroom."""
    target = set(actors)
    document = byml_codec.load(raw)
    changed = False
    for row in document['root']:
        actor = row.get('__RowId')
        if actor in target:
            base = int(row.get('InstanceHeapSize', 0))
            # Enforce at least base + 32 KiB (idempotent floor: native breakables are <= 96 KiB).
            floor = max(base, 0x20000)
            if base < floor:
                row['InstanceHeapSize'] = floor
                changed = True
    return byml_codec.dump(document) if changed else raw


def apply(existing, plain_raw, generated, read_raw_plain, read_raw_zs):
    """Apply breakable container death-drop fixes across standalone tables, native packs, and derived source packs."""
    default_raw = plain_raw.get(DEFAULT_DEATH_PROC_PATH) or read_raw_plain(DEFAULT_DEATH_PROC_PATH)
    always_respawn_raw = (
        plain_raw.get(ALWAYS_RESPAWN_DEATH_PROC_PATH) or read_raw_plain(ALWAYS_RESPAWN_DEATH_PROC_PATH)
    )
    default_root = byml_codec.load(default_raw)['root']
    always_respawn_root = byml_codec.load(always_respawn_raw)['root']

    patched_tables = []
    for table_path in PATCHED_STANDALONE_TABLES:
        cur = plain_raw.get(table_path) or read_raw_plain(table_path)
        updated = patch_death_procedures(cur, default_root)
        plain_raw[table_path] = updated
        patched_tables.append(table_path)

    generated[RANDO_DEFAULT_DEATH_PROC_PATH] = (
        build_child_death_procedures(DEFAULT_WORK, default_root),
        DEFAULT_DEATH_PROC_PATH,
    )
    generated[RANDO_ALWAYS_RESPAWN_DEATH_PROC_PATH] = (
        build_child_death_procedures(ALWAYS_RESPAWN_WORK, default_root, always_respawn_root),
        ALWAYS_RESPAWN_DEATH_PROC_PATH,
    )

    repointed = {}
    candidate_packs = set(NATIVE_PACKS) | {p for p in existing if p.startswith('Pack/Actor/')}
    for path in sorted(candidate_packs):
        actor = path[len('Pack/Actor/'):-len('.pack.zs')]
        raw = existing[path] if path in existing else read_raw_zs(path)
        patched, dp_path = patch_pack(raw, pack_actor=actor)
        if dp_path:
            existing[path] = patched
            repointed[path] = dp_path

    for path, (raw, template) in list(generated.items()):
        if path.startswith('Pack/Actor/') and path.endswith('.pack.zs'):
            actor = path[len('Pack/Actor/'):-len('.pack.zs')]
            patched, dp_path = patch_pack(raw, pack_actor=actor)
            if dp_path:
                generated[path] = (patched, template)
                repointed[path] = dp_path

    existing[ACTOR_INFO_TABLE] = patch_actor_info_heap(
        existing[ACTOR_INFO_TABLE] if ACTOR_INFO_TABLE in existing else read_raw_zs(ACTOR_INFO_TABLE)
    )

    return {
        'standalone_tables': patched_tables,
        'child_tables': [RANDO_DEFAULT_DEATH_PROC_PATH, RANDO_ALWAYS_RESPAWN_DEATH_PROC_PATH],
        'repointed_packs': repointed,
    }
