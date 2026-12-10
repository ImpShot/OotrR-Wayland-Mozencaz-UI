"""Custom 3D monster and boss head/core models for enemy soul items.

Each modeled soul family (all 47 families in ``catalog.souls.FAMILIES``;
regional souls keep ``Obj_Spirit_Poe``) gets its own model
project ``Soul_<mesh>`` built at generation time as a native Ounce BFRES 10.4.0
file (``Model/Soul_<mesh>.Obj_Spirit_Poe.bfres.zs``):

* geometry (shapes, UVs, normals, tangents and skin weights rigged to ``Spine_1``)
  comes from the bundled compact ``RMSH`` mesh pack in ``soul_assets/``;
* skeleton (``FSKL``, 25 Poe bones) comes from ``Model/Obj_Spirit_Poe`` so the 33
  Poe animations and ``Head``-bound ghostly flame aura remain compatible;
* materials (``FMAT`` and ``ShaderAssign``) are grafted directly from the enemy's
  own native ``Model/<enemy>.bfres.zs`` in ``GAME.nup``, preserving full PBR
  normal/roughness/metalness/AO/emission shaders; Queen Gohma and Volvagia remap
  their eye albedo in place to the open-eye textures in ``soul_assets/``.
"""
import struct

from oot_rando.catalog.souls import soul_actor
from oot_rando.formats import bfres_writer, byml_codec as codec
from oot_rando.formats.inspect_resources import decompress, sarc
from oot_rando.paths import resource
from oot_rando.patching.song_models import ACTOR_INFO

ASSETS = resource('patching', 'soul_assets')
POE_FMDB = 'Obj_Spirit_Poe'
POE_MODEL = f'Model/{POE_FMDB}.{POE_FMDB}.bfres.zs'
# Match Sheik's harp (Item_Harp_Sheik: 0.586 m wide x 0.500 m tall) so dropped
# and freestanding monster/boss souls have the same visual presence as song harps.
SOUL_TARGET_EXTENT = 0.56
SOUL_MIN_Y = 0.01

# Unique mesh id -> (native donor BFRES in Model/, ((old_tex, new_tex), ...))
MESH_DONORS = {
    'Stalfos': ('Enemy_Stalfos.Enemy_Stalfos.bfres.zs', ()),
    'Octorok': ('Enemy_Octorok.Enemy_Octorok.bfres.zs', ()),
    'BigOcto': ('Enemy_MiddleBoss_BigOcto.Enemy_MiddleBoss_BigOcto.bfres.zs', ()),
    'Floormaster': ('Enemy_Floormaster.Enemy_Floormaster.bfres.zs', ()),
    'Dodongo': ('Enemy_Dodongo.Enemy_Dodongo.bfres.zs', ()),
    'Keese': ('Enemy_Keese.Enemy_Keese.bfres.zs', ()),
    'Tektite': ('Enemy_Tektite_Red.Enemy_Tektite_Red.bfres.zs', ()),
    'Peahat': ('Enemy_Peahat.Enemy_Peahat.bfres.zs', ()),
    'Lizalfos': ('Enemy_Lizalfos.Enemy_Lizalfos.bfres.zs', ()),
    'GohmaLarva': ('Enemy_Gohma_Larva.Enemy_Gohma_Larva.bfres.zs', ()),
    'Shabom': ('Enemy_Shabom.Enemy_Shabom.bfres.zs', ()),
    'BiriBari': ('Enemy_Bari.Enemy_Bari.bfres.zs', ()),
    'Tailpasaran': ('Enemy_Tailpasaran.Enemy_Tailpasaran.bfres.zs', ()),
    'TorchSlug': ('Enemy_TorchSlug.Enemy_TorchSlug.bfres.zs', ()),
    'Skulltula': ('Enemy_Skulltula.Enemy_Skulltula.bfres.zs', ()),
    'Skullwalltula': ('Enemy_Skullwalltula.Enemy_Skullwalltula.bfres.zs', ()),
    'Moblin': ('Enemy_Moblin.Enemy_Moblin.bfres.zs', ()),
    'Armos': ('Enemy_Amos.Enemy_Amos.bfres.zs', ()),
    'Beamos': ('Enemy_Beamos.Enemy_Beamos.bfres.zs', ()),
    'DekuBaba': ('Enemy_Dekubaba.Enemy_Dekubaba.bfres.zs', ()),
    'DekuScrub': ('Enemy_ScrubDeku.Enemy_ScrubDeku.bfres.zs', ()),
    'Bubble': ('Enemy_Bubble.Enemy_Bubble.bfres.zs', ()),
    'ReDead': ('Enemy_ReDead.Enemy_ReDead.bfres.zs', ()),
    'DeadHand': ('Enemy_DeadHand.Enemy_DeadHand.bfres.zs', ()),
    'FlareDancer': ('Enemy_MiddleBoss_FlareDancer_Core.Enemy_MiddleBoss_FlareDancer_Core.bfres.zs', ()),
    'ShellBlade': ('Enemy_ShellBlade.Enemy_ShellBlade.bfres.zs', ()),
    'LikeLike': ('Enemy_LikeLike.Enemy_LikeLike.bfres.zs', ()),
    'Spike': ('Enemy_Spike.Enemy_Spike.bfres.zs', ()),
    'Anubis': ('Enemy_Anubis.Enemy_Anubis.bfres.zs', ()),
    'FlyingPot': ('Enemy_FlyingPot.Enemy_FlyingPot.bfres.zs', ()),
    'Freezard': ('Enemy_Freezard.Enemy_Freezard.bfres.zs', ()),
    'Stinger': ('Enemy_Stinger.Enemy_Stinger.bfres.zs', ()),
    'Wolfos': ('Enemy_Wolfos.Enemy_Wolfos.bfres.zs', ()),
    'Guay': ('Enemy_Guay.Enemy_Guay.bfres.zs', ()),
    'JabuTentacle': ('Enemy_Tentacle_Red.Enemy_Tentacle_Red.bfres.zs', ()),
    'DarkLink': ('Player_Adult_Dark.Player_Adult_Dark.bfres.zs', ()),
    'IronKnuckle': ('Enemy_IronKnuckle_Silver.Enemy_IronKnuckle_Silver.bfres.zs', ()),
    'Gohma': ('Enemy_DungeonBoss_Gohma.Enemy_DungeonBoss_Gohma.bfres.zs',
              (('Mt_Eyeball_Enemy_DungeonBoss_Gohma_Alb', 'Soul_Gohma_Eye_v4_Alb_________________'),)),
    'KingDodongo': ('Enemy_DungeonBoss_Dodongo.Enemy_DungeonBoss_Dodongo.bfres.zs', ()),
    'Barinade': ('Enemy_DungeonBoss_Barinade.Enemy_DungeonBoss_Barinade.bfres.zs', ()),
    'PhantomGanon': ('Npc_DungeonBoss_PhantomGanon.Npc_DungeonBoss_PhantomGanon.bfres.zs', ()),
    'Volvagia': ('Enemy_DungeonBoss_Volvagia.Enemy_DungeonBoss_Volvagia.bfres.zs',
                 (('Mt_Eye_Enemy_DungeonBoss_Volvagia_Alb', 'Soul_Volvagia_Eye_v4_Alb_____________'),)),
    'Morpha': ('Enemy_DungeonBoss_Morpha.Enemy_DungeonBoss_Morpha.bfres.zs', ()),
    'BongoBongo': ('Enemy_DungeonBoss_BongoBongo.Enemy_DungeonBoss_BongoBongo.bfres.zs', ()),
    'Twinrova': ('Enemy_DungeonBoss_Twinrova.Enemy_DungeonBoss_Twinrova.bfres.zs', ()),
}

# Family id -> shared mesh id (Wallmaster shares Floormaster's model; BabyDodongo shares Dodongo's).
FAMILY_MESH = {
    **{k: k for k in MESH_DONORS},
    'Wallmaster': 'Floormaster',
    'BabyDodongo': 'Dodongo',
}

# Material overrides for donors whose base BFRES binds un-animated placeholder textures
# swapped at runtime via FMAB (Enemy_FlyingPot_Dictionary / SpiritTemple frame 4).
MESH_MAT_SPECS = {
    'FlyingPot': {
        'Mt_Pot_A': {
            'textures': ['Rock_Pot_A_04_Alb', 'Rock_Pot_A_04_Nrm', 'Rock_Pot_A_04_Rgh'],
        },
    },
}


def mesh_for_soul_item(item):
    """Mesh id of ``Soul (<key>)``, or None when it keeps vanilla ``Obj_Spirit_Poe``."""
    if not item.startswith('Soul (') or not item.endswith(')'):
        return None
    key = item[len('Soul ('):-1]
    return FAMILY_MESH.get(key)


def project_of_mesh(mesh_id):
    return 'Soul_' + mesh_id


def _remap_donor_textures(donor_bytes, remaps):
    if not remaps:
        return donor_bytes
    out = bytearray(donor_bytes)
    for old, new in remaps:
        if len(old) != len(new):
            raise ValueError(f'Soul texture remap length mismatch: {old} -> {new}')
        needle = struct.pack('<H', len(old)) + old.encode('ascii') + b'\0'
        pos = out.find(needle)
        if pos < 0:
            raise ValueError('Soul donor texture string not found: ' + old)
        while pos >= 0:
            out[pos:pos + len(needle)] = struct.pack('<H', len(new)) + new.encode('ascii') + b'\0'
            pos = out.find(needle, pos + len(needle))
    return bytes(out)


def _donor_material_skin_counts(donor_raw):
    """Map each material name in ``donor_raw`` to its native ``FSHP.vtxSkinCount`` set."""
    fmdl = struct.unpack_from('<Q', donor_raw, 0x28)[0]
    fshp0 = struct.unpack_from('<Q', donor_raw, fmdl + 0x28)[0]
    fmat0 = struct.unpack_from('<Q', donor_raw, fmdl + 0x38)[0]
    fshp_cnt = struct.unpack_from('<H', donor_raw, fmdl + 0x6A)[0]
    fmat_cnt = struct.unpack_from('<H', donor_raw, fmdl + 0x6C)[0]
    mat_names = [
        bfres_writer._read_string(donor_raw, struct.unpack_from('<Q', donor_raw, fmat0 + m * 0xB0 + 8)[0])
        for m in range(fmat_cnt)
    ]
    skins = {}
    for s in range(fshp_cnt):
        fs = fshp0 + s * 0x60
        _, _, mat_idx, _, _, _, vtx_skin, _, _, _, _ = struct.unpack_from('<QHHHHHBBBBH', donor_raw, fs + 0x48)
        skins.setdefault(mat_names[mat_idx], set()).add(vtx_skin)
    return skins


def _normalize_mesh_skin_counts(mesh_pack, donor_raw, mat_specs=None):
    """Match each shape's ``vtxSkinCount`` (``gsys_weight``) and skin attributes to ``donor_raw``.

    ``Model.Product.110.bfsha`` only ships compiled shader binaries for the
    ``gsys_weight`` values used by native shapes of each material. All bundled
    soul meshes are rigidly weighted to ``Spine_1`` (index 0, weight 1.0) with
    ``vtx_skin = 4``; adjusting ``vtx_skin``/``skin_inf`` and ``_i*``/``_w*``
    attributes prevents missing-shader orange fallback on 1-weight and 6-weight
    native materials (such as ``Enemy_FlyingPot``'s ``Mt_Pot_A``).
    """
    donor_skins = _donor_material_skin_counts(donor_raw)
    mat_names, shapes, _, _ = bfres_writer.load_mesh_pack(mesh_pack)
    mat_specs = mat_specs or {}
    changed = False

    for sh in shapes:
        mname = mat_names[sh['mat_idx']]
        src_mname = mat_specs.get(mname, {}).get('source', mname)
        valid_skins = donor_skins.get(src_mname)
        if not valid_skins:
            continue
        chosen = 4 if 4 in valid_skins else min(valid_skins)
        if chosen == sh['vtx_skin'] and chosen == sh['skin_inf'] and chosen <= 4:
            continue
        changed = True
        sh['vtx_skin'] = chosen
        sh['skin_inf'] = chosen
        if chosen == 0:
            if sh['skin_cnt']:
                sh['bone_idx'] = struct.unpack_from('<H', sh['skin_indices'], 0)[0]
                sh['skin_cnt'] = 0
                sh['skin_indices'] = b''
            sh['attrs'] = [a for a in sh['attrs'] if a[0] not in ('_i0', '_w0', '_i1', '_w1')]
        elif chosen == 1:
            new_attrs = []
            for a in sh['attrs']:
                if a[0] in ('_w0', '_i1', '_w1'):
                    continue
                if a[0] == '_i0':
                    new_attrs.append(['_i0', 0x0203, a[2], a[3], a[4]])
                else:
                    new_attrs.append(a)
            sh['attrs'] = new_attrs
        elif chosen > 4:
            have = {a[0] for a in sh['attrs']}
            extra = bytearray()
            stride = sh['stride']
            if '_i1' not in have:
                sh['attrs'].append(['_i1', 0x0B03, 0, stride + len(extra), 0])
                extra.extend(b'\x00\x00\x00\x00')
            if '_w1' not in have:
                sh['attrs'].append(['_w1', 0x0B01, 0, stride + len(extra), 0])
                extra.extend(b'\x00\x00\x00\x00')
            if extra:
                suffix = bytes(extra)
                new_stride = stride + len(suffix)
                vtx_cnt = sh['vtx_cnt']
                vbuf = sh['vbuf']
                expanded = bytearray(new_stride * vtx_cnt)
                for v in range(vtx_cnt):
                    src = v * stride
                    dst = v * new_stride
                    expanded[dst:dst + stride] = vbuf[src:src + stride]
                    expanded[dst + stride:dst + new_stride] = suffix
                sh['vbuf'] = bytes(expanded)
                sh['stride'] = new_stride

    return bfres_writer.pack_mesh_pack(mat_names, shapes) if changed else mesh_pack


def build_soul_model(read_raw, mesh_id, poe_raw=None):
    """Return ``(bfres_bytes, aabb_min, aabb_max, extra_textures)`` for ``mesh_id``."""
    donor_file, remaps = MESH_DONORS[mesh_id]
    if poe_raw is None:
        poe_raw = read_raw(POE_MODEL)
    donor_raw = _remap_donor_textures(read_raw('Model/' + donor_file), remaps)
    mat_specs = MESH_MAT_SPECS.get(mesh_id)
    mesh_pack = bfres_writer.scale_mesh_pack(
        decompress((ASSETS / f'{mesh_id}.mesh.zstd').read_bytes(), {}),
        SOUL_TARGET_EXTENT,
        min_y=SOUL_MIN_Y,
    )
    mesh_pack = _normalize_mesh_skin_counts(mesh_pack, donor_raw, mat_specs)
    _, _, aabb_min, aabb_max = bfres_writer.load_mesh_pack(mesh_pack)
    project = project_of_mesh(mesh_id)
    built = bfres_writer.build_native_bfres(
        f'{project}.{POE_FMDB}', POE_FMDB, mesh_pack, poe_raw, donor_raw,
        mat_specs=mat_specs,
    )
    textures = {
        f'Tex/{new}.bntx.zs': (decompress((ASSETS / f'{new}.bntx.zstd').read_bytes(), {}),
                               f'Tex/{old}.bntx.zs')
        for old, new in remaps
    }
    return built, aabb_min, aabb_max, textures


def _repoint_soul_pack(pack_bytes, actor, project):
    files = sarc(pack_bytes)
    info_path = f'Component/ModelInfo/{actor}.engine__component__ModelInfo.bgyml'
    doc = codec.load(files[info_path])
    doc['root']['FmdbName'] = POE_FMDB
    doc['root']['ModelProjectName'] = project
    # Enemy materials do not carry Obj_Spirit_Poe's colour-variation FMAB.
    doc['root'].pop('ModelVariationAnims', None)
    files[info_path] = codec.dump(doc)
    return codec.build_sarc(files)


def build_files(read_raw, read_pack_bytes, soul_items):
    """Return ``(modified, new_packs, new_resources)`` for custom soul models.

    ``read_pack_bytes(actor)`` returns the raw SARC bytes of ``Pack/Actor/<actor>.pack.zs``
    already generated by ``soul_adapter.build_soul_files``.
    """
    needed = [(item, soul_actor(item), mesh_for_soul_item(item))
              for item in sorted(set(soul_items))]
    needed = [(item, actor, mesh_id) for item, actor, mesh_id in needed if mesh_id is not None]
    if not needed:
        return {}, {}, {}

    poe_raw = read_raw(POE_MODEL)
    built_meshes = {}
    new_resources = {}
    new_packs = {}
    row_updates = {}

    for _, actor, mesh_id in needed:
        if mesh_id not in built_meshes:
            built, aabb_min, aabb_max, texs = build_soul_model(read_raw, mesh_id, poe_raw)
            project = project_of_mesh(mesh_id)
            new_resources[f'Model/{project}.{POE_FMDB}.bfres.zs'] = (built, POE_MODEL)
            new_resources.update(texs)
            built_meshes[mesh_id] = (project, aabb_min, aabb_max, len(built))
        project, aabb_min, aabb_max, model_len = built_meshes[mesh_id]
        new_packs[f'Pack/Actor/{actor}.pack.zs'] = _repoint_soul_pack(
            read_pack_bytes(actor), actor, project)
        row_updates[actor] = (project, aabb_min, aabb_max, model_len)

    table = codec.load(read_raw(ACTOR_INFO))
    by_id = {r['__RowId']: r for r in table['root']}
    for actor, (project, aabb_min, aabb_max, model_len) in row_updates.items():
        row = by_id[actor]
        row['ModelProjectName'] = project
        row.pop('ModelVariationFmabName', None)
        row.pop('ASInfoAutoPlayMaterials', None)
        row['ModelAabbMin'] = {'X': aabb_min[0], 'Y': aabb_min[1], 'Z': aabb_min[2]}
        row['ModelAabbMax'] = {'X': aabb_max[0], 'Y': aabb_max[1], 'Z': aabb_max[2]}
        row['InstanceHeapSize'] = max(row.get('InstanceHeapSize', 0), model_len * 2 + 0x40000)
    return {ACTOR_INFO: codec.dump(table)}, new_packs, new_resources
