"""Custom models for dungeon-specific boss keys and the Bottom of the Well key ring.

* Boss keys (``Item_BossKey_<folder>`` for Forest, Fire, Water, Shadow, Spirit
  and Ganon): copies of the native ``Item_Dungeon_BossKey`` BFRES under
  ``Model/Rando_BossKey_<short>.Item_Dungeon_BossKey.bfres.zs`` with the gem's
  reflection map remapped in place to ``random_bosskey_<dungeon>_Emc`` (27
  characters, offsets preserved) and ``ns_param_color0..2`` set to the dungeon's
  gem tint.
* Bottom of the Well key ring (``Item_KeyRing_Well``): custom 5-key ring with
  the rose-magenta hexagonal eye-and-tear pendant built as a native BFRES 10.4
  model (``Model/Rando_KeyRing_Well.Obj_Dungeon_SmallKey.bfres.zs``) from its
  compact ``RMSH`` geometry and ``Obj_Dungeon_SmallKey``'s native skeleton and
  shader. Other dungeon key rings keep ``Obj_Dungeon_SmallKey`` unchanged.
"""
import struct

from oot_rando.catalog.keys import BOSS_PREFIX, RING_PREFIX, actor_folder
from oot_rando.formats import bfres_writer, byml_codec as codec
from oot_rando.formats.inspect_resources import decompress, sarc
from oot_rando.paths import resource
from oot_rando.patching.song_models import (
    ACTOR_INFO,
    FLOAT4,
    SHADER_NAMES,
    material_params,
    shader_keys,
)

ASSETS = resource('patching', 'key_assets')
BOSS_KEY_FMDB = 'Item_Dungeon_BossKey'
BOSS_KEY_MODEL = f'Model/{BOSS_KEY_FMDB}.{BOSS_KEY_FMDB}.bfres.zs'
BOSS_KEY_GEM_MAT = 'Mt_Item_Dungeon_BossKey_Gem'
NATIVE_BOSS_KEY_EMC = 'Mt_Item_Dungeon_BossKey_Emc'
SMALL_KEY_FMDB = 'Obj_Dungeon_SmallKey'
SMALL_KEY_MODEL = f'Model/{SMALL_KEY_FMDB}.{SMALL_KEY_FMDB}.bfres.zs'
SMALL_KEY_MAT = 'Mt_Obj_Dungeon_SmallKey'
WELL_RING_ACTOR = RING_PREFIX + 'Well'
WELL_RING_PROJECT = 'Rando_KeyRing_Well'
WELL_PINK_TEX = 'random_botw_pink0000000_Alb'

# Dungeon folder -> (project suffix, custom 27-char Emc texture, (color0, color1, color2)).
BOSS_KEY_SPECS = {
    'ForestTemple': (
        'Forest', 'random_bosskey_forest01_Emc',
        ((0.0627, 0.38, 0.2014, 1.0), (0.03135, 0.19, 0.1007, 1.0), (0.1053167, 0.638283, 0.338289976, 1.0)),
    ),
    'FireTemple': (
        'Fire', 'random_bosskey_fire0001_Emc',
        ((0.38, 0.09913044, 0.07765217, 1.0), (0.19, 0.04956522, 0.0388260856, 1.0), (0.638283, 0.166508615, 0.130431741, 1.0)),
    ),
    'WaterTemple': (
        'Water', 'random_bosskey_water001_Emc',
        ((0.0566274524, 0.207137257, 0.38, 1.0), (0.0283137262, 0.103568628, 0.19, 1.0), (0.09511668, 0.347926825, 0.638283, 1.0)),
    ),
    'SpiritTemple': (
        'Spirit', 'random_bosskey_spirit01_Emc',
        ((0.38, 0.241393447, 0.0607377067, 1.0), (0.19, 0.120696723, 0.0303688534, 1.0), (0.638283, 0.405466646, 0.102020644, 1.0)),
    ),
    'ShadowTemple': (
        'Shadow', 'random_bosskey_shadow01_Emc',
        ((0.272573829, 0.157130808, 0.38, 1.0), (0.136286914, 0.0785654038, 0.19, 1.0), (0.4578401, 0.263931364, 0.638283, 1.0)),
    ),
    'InsideGanonCastle': (
        'Ganon', 'random_bosskey_ganon001_Emc',
        ((0.38, 0.327049166, 0.116803281, 1.0), (0.19, 0.163524583, 0.05840164, 1.0), (0.638283, 0.5493419, 0.196193546, 1.0)),
    ),
}
TINT_PARAMS = ('ns_param_color0', 'ns_param_color1', 'ns_param_color2')


def boss_key_project(folder):
    return 'Rando_BossKey_' + BOSS_KEY_SPECS[folder][0]


def boss_key_model(native_model, keys, folder):
    """Copy of ``Item_Dungeon_BossKey`` BFRES tinted and remapped for ``folder``."""
    _, emc_name, colours = BOSS_KEY_SPECS[folder]
    if len(emc_name) != len(NATIVE_BOSS_KEY_EMC):
        raise ValueError('Boss key Emc texture length mismatch: ' + emc_name)
    params = material_params(native_model).get(BOSS_KEY_GEM_MAT)
    if params is None:
        raise ValueError('Boss key gem material missing: ' + BOSS_KEY_GEM_MAT)
    out = bytearray(native_model)
    needle = struct.pack('<H', len(NATIVE_BOSS_KEY_EMC)) + NATIVE_BOSS_KEY_EMC.encode('ascii') + b'\0'
    pos = out.find(needle)
    if pos < 0 or out.find(needle, pos + 1) >= 0:
        raise ValueError('Unexpected boss key Emc string in BFRES.')
    out[pos:pos + len(needle)] = struct.pack('<H', len(emc_name)) + emc_name.encode('ascii') + b'\0'
    for pname, rgba in zip(TINT_PARAMS, colours):
        kind, voff = params[keys[pname]]
        if kind != FLOAT4:
            raise ValueError('Unexpected boss key colour parameter type: ' + pname)
        struct.pack_into('<4f', out, voff, *rgba)
    return bytes(out)


def well_keyring_model(native_small_key, keys):
    """Build ``(bfres_bytes, aabb_min, aabb_max)`` of the Bottom of the Well key ring."""
    mesh = decompress((ASSETS / 'Keyring_BottomOfTheWell.mesh.zstd').read_bytes(), {})
    _, _, aabb_min, aabb_max = bfres_writer.load_mesh_pack(mesh)
    built = bfres_writer.build_native_bfres(
        f'{WELL_RING_PROJECT}.{SMALL_KEY_FMDB}', SMALL_KEY_FMDB,
        mesh, native_small_key, native_small_key,
        mat_specs={
            'Mt_Keyring_BottomOfTheWell_Rose': {
                'source': SMALL_KEY_MAT,
                'textures': [
                    WELL_PINK_TEX, 'Mt_Item_Dungeon_BossKey_Nrm',
                    'Mt_Item_Dungeon_BossKey_Rgh', 'Mt_Item_Dungeon_BossKey_Mtl',
                    'Mt_Item_Dungeon_BossKey_AO', 'CmnTex_Chara_Fake_Specular_Obj_Rupee_Metal_Emc',
                ],
                'scalars': {
                    keys['ns_param_scalar0']: 0.2,
                    keys['ns_param_scalar1']: 1.0,
                    keys['ns_emission_intensity']: 0.5,
                },
            },
            'Mt_Keyring_Silver_Ring': {'source': SMALL_KEY_MAT},
            'Mt_Pendant_Dark_Silver': {'source': SMALL_KEY_MAT},
        },
    )
    return built, aabb_min, aabb_max


def _repoint_actor_pack(pack_bytes, actor, fmdb, project):
    files = sarc(pack_bytes)
    info_path = f'Component/ModelInfo/{actor}.engine__component__ModelInfo.bgyml'
    doc = codec.load(files[info_path])
    doc['root']['FmdbName'] = fmdb
    doc['root']['ModelProjectName'] = project
    files[info_path] = codec.dump(doc)
    return codec.build_sarc(files)


def build_files(read_raw, read_pack_bytes, key_actors):
    """Return ``(modified, new_packs, new_resources)`` for ``key_actors``."""
    target_boss = [a for a in sorted(set(key_actors))
                   if a.startswith(BOSS_PREFIX) and actor_folder(a) in BOSS_KEY_SPECS]
    has_well_ring = WELL_RING_ACTOR in key_actors
    if not target_boss and not has_well_ring:
        return {}, {}, {}

    keys = shader_keys(read_raw(SHADER_NAMES))
    new_packs, new_resources = {}, {}
    row_updates = {}

    if target_boss:
        native_bk = read_raw(BOSS_KEY_MODEL)
        for actor in target_boss:
            folder = actor_folder(actor)
            project = boss_key_project(folder)
            _, emc_name, _ = BOSS_KEY_SPECS[folder]
            new_resources[f'Model/{project}.{BOSS_KEY_FMDB}.bfres.zs'] = (
                boss_key_model(native_bk, keys, folder), BOSS_KEY_MODEL)
            new_resources[f'Tex/{emc_name}.bntx.zs'] = (
                decompress((ASSETS / f'{emc_name}.bntx.zstd').read_bytes(), {}),
                f'Tex/{NATIVE_BOSS_KEY_EMC}.bntx.zs')
            new_packs[f'Pack/Actor/{actor}.pack.zs'] = _repoint_actor_pack(
                read_pack_bytes(actor), actor, BOSS_KEY_FMDB, project)
            row_updates[actor] = {'ModelProjectName': project}

    if has_well_ring:
        native_sk = read_raw(SMALL_KEY_MODEL)
        built, aabb_min, aabb_max = well_keyring_model(native_sk, keys)
        new_resources[f'Model/{WELL_RING_PROJECT}.{SMALL_KEY_FMDB}.bfres.zs'] = (built, SMALL_KEY_MODEL)
        new_resources[f'Tex/{WELL_PINK_TEX}.bntx.zs'] = (
            decompress((ASSETS / f'{WELL_PINK_TEX}.bntx.zstd').read_bytes(), {}),
            'Tex/Mt_Obj_Dungeon_SmallKey_Alb.bntx.zs')
        new_packs[f'Pack/Actor/{WELL_RING_ACTOR}.pack.zs'] = _repoint_actor_pack(
            read_pack_bytes(WELL_RING_ACTOR), WELL_RING_ACTOR, SMALL_KEY_FMDB, WELL_RING_PROJECT)
        row_updates[WELL_RING_ACTOR] = {
            'ModelProjectName': WELL_RING_PROJECT,
            'ModelAabbMin': {'X': aabb_min[0], 'Y': aabb_min[1], 'Z': aabb_min[2]},
            'ModelAabbMax': {'X': aabb_max[0], 'Y': aabb_max[1], 'Z': aabb_max[2]},
            '_min_heap': len(built) * 2 + 0x20000,
        }

    table = codec.load(read_raw(ACTOR_INFO))
    by_id = {r['__RowId']: r for r in table['root']}
    for actor, patch in row_updates.items():
        row = by_id[actor]
        min_heap = patch.pop('_min_heap', 0)
        row.update(patch)
        if min_heap:
            row['InstanceHeapSize'] = max(row.get('InstanceHeapSize', 0), min_heap)
    return {ACTOR_INFO: codec.dump(table)}, new_packs, new_resources
