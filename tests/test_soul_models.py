"""Custom 3D monster and boss soul models (soul_models.py)."""
import os
import struct
import unittest

import _src_path  # noqa: F401
from oot_rando.catalog import souls as soul_catalog
from oot_rando.formats import bfres_writer, byml_codec as codec
from oot_rando.formats.inspect_resources import decompress, sarc
from oot_rando.patching import song_models, soul_adapter, soul_models

NUP = os.environ.get('OOT_NUP')


def _text(name):
    raw = name.encode('ascii')
    return struct.pack('<H', len(raw)) + raw + b'\0'


class SoulAssetUnitTests(unittest.TestCase):
    def test_family_coverage_and_fallbacks(self):
        all_families = [row[0] for row in soul_catalog.FAMILIES]
        self.assertEqual(len(all_families), 47)
        modeled = [f for f in all_families if soul_models.mesh_for_soul_item(f'Soul ({f})') is not None]
        unmodeled = [f for f in all_families if soul_models.mesh_for_soul_item(f'Soul ({f})') is None]
        self.assertEqual(len(modeled), 46)
        self.assertEqual(unmodeled, ['IronKnuckle'])
        self.assertEqual(soul_models.mesh_for_soul_item('Soul (Wallmaster)'), 'Floormaster')
        self.assertEqual(soul_models.mesh_for_soul_item('Soul (BabyDodongo)'), 'Dodongo')
        self.assertIsNone(soul_models.mesh_for_soul_item('Soul (Region:DekuTree)'))
        self.assertIsNone(soul_models.mesh_for_soul_item('Hookshot'))

    def test_bundled_eye_textures_match_donor_string_lengths(self):
        for mesh_id in ('Gohma', 'Volvagia'):
            _, remaps = soul_models.MESH_DONORS[mesh_id]
            self.assertEqual(len(remaps), 1)
            old_tex, new_tex = remaps[0]
            self.assertEqual(len(old_tex), len(new_tex))
            raw = decompress((soul_models.ASSETS / f'{new_tex}.bntx.zstd').read_bytes(), {})
            self.assertEqual(raw[:4], b'BNTX')
            self.assertIn(_text(new_tex), raw)

    def test_all_soul_meshes_rig_to_poe_spine(self):
        for mesh_id in sorted(soul_models.MESH_DONORS):
            raw = decompress((soul_models.ASSETS / f'{mesh_id}.mesh.zstd').read_bytes(), {})
            mat_names, shapes, lo, hi = bfres_writer.load_mesh_pack(raw)
            self.assertEqual(bfres_writer.pack_mesh_pack(mat_names, shapes), raw, mesh_id)
            self.assertGreaterEqual(lo[1], -0.02, mesh_id)
            self.assertGreater(hi[1], 0.30, mesh_id)
            for shape in shapes:
                attrs = {a[0] for a in shape['attrs']}
                self.assertIn('_i0', attrs, mesh_id)

            scaled = bfres_writer.scale_mesh_pack(
                raw, soul_models.SOUL_TARGET_EXTENT, min_y=soul_models.SOUL_MIN_Y
            )
            _, _, slo, shi = bfres_writer.load_mesh_pack(scaled)
            max_span = max(shi[i] - slo[i] for i in range(3))
            self.assertAlmostEqual(max_span, soul_models.SOUL_TARGET_EXTENT, places=3, msg=mesh_id)
            self.assertGreaterEqual(slo[1], 0.0, mesh_id)


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class SoulModelGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(NUP)
        cls.members = effective_members(cls.nup)
        cls.dicts = dictionaries(cls.nup)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def read_raw(self, path):
        return decompress(self.nup.read(self.members[path]), self.dicts)

    def test_all_46_modeled_families_build_valid_native_bfres_and_leave_fallbacks_vanilla(self):
        items = [f'Soul ({row[0]})' for row in soul_catalog.FAMILIES] + ['Soul (Region:DekuTree)']
        base_mod, base_new = soul_adapter.build_soul_files(self.read_raw, items, ())
        smod_mod, smod_packs, smod_res = soul_models.build_files(
            lambda p: base_mod[p] if p in base_mod else self.read_raw(p),
            lambda a: base_new[f'Pack/Actor/{a}.pack.zs'][0],
            items,
        )
        # 44 unique BFRES models + 2 custom boss eye BNTXs = 46 new resource files.
        model_files = {p for p in smod_res if p.startswith('Model/')}
        tex_files = {p for p in smod_res if p.startswith('Tex/')}
        self.assertEqual(len(model_files), 44)
        self.assertEqual(len(tex_files), 2)
        self.assertEqual(len(smod_packs), 46)

        ext_strings = self.read_raw(song_models.SHADER_NAMES)
        for mesh_id, (_, remaps) in soul_models.MESH_DONORS.items():
            project = soul_models.project_of_mesh(mesh_id)
            path = f'Model/{project}.{soul_models.POE_FMDB}.bfres.zs'
            self.assertNotIn(path, self.members)
            bfres_bytes, tmpl = smod_res[path]
            self.assertEqual(tmpl, soul_models.POE_MODEL)
            self.assertEqual(struct.unpack_from('<HBB', bfres_bytes, 0x0C), (0xFEFF, 12, 0), mesh_id)
            self.assertEqual(struct.unpack_from('<HH', bfres_bytes, 0xEC), (1, 2), mesh_id)
            fmdl = struct.unpack_from('<Q', bfres_bytes, 0x28)[0]
            self.assertNotEqual(struct.unpack_from('<Q', bfres_bytes, fmdl + 0x48)[0], 0, mesh_id)
            self.assertGreaterEqual(struct.unpack_from('<H', bfres_bytes, fmdl + 0x6E)[0], 1, mesh_id)
            self.assertEqual(struct.unpack_from('<H', bfres_bytes, fmdl + 0x70)[0], 0, mesh_id)
            fmat0 = struct.unpack_from('<Q', bfres_bytes, fmdl + 0x38)[0]
            fmat_c = struct.unpack_from('<H', bfres_bytes, fmdl + 0x6C)[0]
            for m_idx in range(fmat_c):
                self.assertEqual(
                    struct.unpack_from('<H', bfres_bytes, fmat0 + m_idx * 0xB0 + 0xA0)[0],
                    m_idx,
                    f'{mesh_id}: FMAT[{m_idx}].sectionIndex',
                )
            param_dicts = bfres_writer.resolve_external_shader_dicts(bfres_bytes, ext_strings)
            self.assertTrue(param_dicts, mesh_id)
            for pdict in param_dicts:
                self.assertGreaterEqual(bfres_writer.lookup_resdic(pdict, 'gsys_material_id'), 0, mesh_id)
            # Every grafted native enemy material parses cleanly through material_params.
            mats = song_models.material_params(bfres_bytes)
            self.assertTrue(mats, mesh_id)
            for old_tex, new_tex in remaps:
                self.assertIn(_text(new_tex), bfres_bytes)
                self.assertNotIn(_text(old_tex), bfres_bytes)

        rows = {r['__RowId']: r for r in codec.load(smod_mod[song_models.ACTOR_INFO])['root']}
        # Wallmaster shares Floormaster's project at song-harp scale; ModelVariationAnims/Fmab stripped.
        wall_actor = soul_catalog.soul_actor('Soul (Wallmaster)')
        self.assertEqual(rows[wall_actor]['ModelProjectName'], 'Soul_Floormaster')
        self.assertNotIn('ModelVariationFmabName', rows[wall_actor])
        self.assertNotIn('ASInfoAutoPlayMaterials', rows[wall_actor])
        wall_min, wall_max = rows[wall_actor]['ModelAabbMin'], rows[wall_actor]['ModelAabbMax']
        wall_span = max(wall_max[k] - wall_min[k] for k in ('X', 'Y', 'Z'))
        self.assertAlmostEqual(wall_span, soul_models.SOUL_TARGET_EXTENT, places=3)
        self.assertGreaterEqual(wall_min['Y'], 0.0)
        wall_pack = sarc(smod_packs[f'Pack/Actor/{wall_actor}.pack.zs'])
        wall_minfo = codec.load(wall_pack[f'Component/ModelInfo/{wall_actor}.engine__component__ModelInfo.bgyml'])['root']
        self.assertNotIn('ModelVariationAnims', wall_minfo)
        self.assertEqual(wall_minfo['ModelProjectName'], 'Soul_Floormaster')

        # IronKnuckle and regional souls stay on vanilla Obj_Spirit_Poe with variation FMAB intact.
        for fallback in ('Soul (IronKnuckle)', 'Soul (Region:DekuTree)'):
            actor = soul_catalog.soul_actor(fallback)
            self.assertNotIn(f'Pack/Actor/{actor}.pack.zs', smod_packs)
            self.assertEqual(rows[actor]['ModelProjectName'], soul_models.POE_FMDB)
            self.assertIn('ModelVariationFmabName', rows[actor])


if __name__ == '__main__':
    unittest.main()
