"""Native Ounce BFRES v10.4.0 builder and compact RMSH mesh codec."""
import os
import struct
import unittest

import _src_path  # noqa: F401
from oot_rando.formats import bfres_writer
from oot_rando.formats.inspect_resources import decompress
from oot_rando.patching import key_models, song_models, soul_models

NUP = os.environ.get('OOT_NUP')


class ResDicTests(unittest.TestCase):
    def test_patricia_trie_round_trips_queries_and_rejects_misses(self):
        for names in (
            ['Head'],
            ['Root', 'Skl_Root', 'Spine_1', 'Spine_2', 'Head'],
            ['Mt_A', 'Mt_AB', 'Mt_ABC', 'Mt_ABD', 'Mt_B'],
            sorted(soul_models.MESH_DONORS),
        ):
            with self.subTest(count=len(names)):
                nodes = bfres_writer.build_resdic_nodes(names)
                self.assertEqual(len(nodes), len(names) + 1)
                for idx, name in enumerate(names):
                    self.assertEqual(bfres_writer.lookup_resdic(nodes, name), idx)
                self.assertEqual(bfres_writer.lookup_resdic(nodes, ''), -1)
                self.assertEqual(bfres_writer.lookup_resdic(nodes, 'Absent_Key'), -1)
                self.assertEqual(bfres_writer.lookup_resdic(nodes, names[0] + '_extra'), -1)

    def test_duplicate_keys_raise(self):
        with self.assertRaises(ValueError):
            bfres_writer.build_resdic_nodes(['Same', 'Same'])


class MeshPackTests(unittest.TestCase):
    def test_bundled_mesh_packs_have_valid_geometry_and_bounds(self):
        paths = [key_models.ASSETS / 'Keyring_BottomOfTheWell.mesh.zstd'] + [
            soul_models.ASSETS / f'{mesh_id}.mesh.zstd' for mesh_id in sorted(soul_models.MESH_DONORS)
        ]
        for path in paths:
            with self.subTest(mesh=path.name):
                raw = decompress(path.read_bytes(), {})
                self.assertEqual(raw[:8], bfres_writer.MESH_MAGIC)
                materials, shapes, lo, hi = bfres_writer.load_mesh_pack(raw)
                self.assertTrue(shapes)
                self.assertTrue(materials)
                for axis in range(3):
                    self.assertLess(lo[axis], hi[axis])
                for shape in shapes:
                    self.assertGreater(shape['vtx_cnt'], 0)
                    self.assertGreater(len(shape['vbuf']), 0)
                    self.assertTrue(shape['lods'])
                    self.assertLess(shape['mat_idx'], len(materials))
                    attr_names = [a[0] for a in shape['attrs']]
                    self.assertIn('_p0', attr_names)


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class NativeBfresTests(unittest.TestCase):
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

    def test_resdic_matches_native_poe_skeleton_dictionary_bit_for_bit(self):
        poe = self.read_raw(soul_models.POE_MODEL)
        fmdl = struct.unpack_from('<Q', poe, 0x28)[0]
        fskl = struct.unpack_from('<Q', poe, fmdl + 0x18)[0]
        dict_off = struct.unpack_from('<Q', poe, fskl + 0x08)[0]
        count = struct.unpack_from('<I', poe, dict_off + 4)[0]
        names = []
        native_tuples = []
        for i in range(count + 1):
            ref, left, right, sptr = struct.unpack_from('<IHHQ', poe, dict_off + 8 + i * 16)
            if i > 0:
                slen = struct.unpack_from('<H', poe, sptr)[0]
                names.append(poe[sptr + 2:sptr + 2 + slen].decode('utf-8'))
            native_tuples.append((ref, left, right))
        rebuilt = [(r, l, ri) for r, l, ri, _ in bfres_writer.build_resdic_nodes(names)]
        self.assertEqual(rebuilt, native_tuples)

    def test_extract_and_rebuild_preserves_ounce_bfres_invariants(self):
        small_key = self.read_raw(key_models.SMALL_KEY_MODEL)
        mesh = bfres_writer.extract_mesh_pack(small_key)
        rebuilt = bfres_writer.build_native_bfres(
            'Rando_Test.Obj_Dungeon_SmallKey', 'Obj_Dungeon_SmallKey',
            mesh, small_key, small_key)
        self.assertEqual(rebuilt[:8], b'FRES    ')
        # Version 10.4.0, ExternalFlags = 0x2 (HasExternalString), 6-section _RLT.
        self.assertEqual(struct.unpack_from('<BBBB', rebuilt, 0x08), (0, 4, 10, 0))
        self.assertEqual(struct.unpack_from('<HBB', rebuilt, 0x0C), (0xFEFF, 12, 0))
        self.assertEqual(struct.unpack_from('<HH', rebuilt, 0xEC), (1, 2))
        fmdl = struct.unpack_from('<Q', rebuilt, 0x28)[0]
        self.assertNotEqual(struct.unpack_from('<Q', rebuilt, fmdl + 0x48)[0], 0)
        self.assertGreaterEqual(struct.unpack_from('<H', rebuilt, fmdl + 0x6E)[0], 1)
        self.assertEqual(struct.unpack_from('<H', rebuilt, fmdl + 0x70)[0], 0)
        ext_strings = self.read_raw(song_models.SHADER_NAMES)
        param_dicts = bfres_writer.resolve_external_shader_dicts(rebuilt, ext_strings)
        self.assertTrue(param_dicts)
        for pdict in param_dicts:
            self.assertGreaterEqual(bfres_writer.lookup_resdic(pdict, 'gsys_material_id'), 0)
        rlt_pos, file_size = struct.unpack_from('<II', rebuilt, 0x18)
        self.assertEqual(file_size, len(rebuilt))
        self.assertEqual(rebuilt[rlt_pos:rlt_pos + 4], b'_RLT')
        sec_cnt = struct.unpack_from('<I', rebuilt, rlt_pos + 8)[0]
        self.assertEqual(sec_cnt, 6)
        sections = [struct.unpack_from('<QIIII', rebuilt, rlt_pos + 16 + i * 24) for i in range(6)]
        # Non-overlapping GPU index (sec 1), vertex (sec 2) and memory pool (sec 4) sections.
        self.assertEqual(sections[1][1] % 0x1000, 0)
        self.assertEqual(sections[1][1] + sections[1][2], sections[2][1])
        self.assertEqual(sections[2][1] + sections[2][2], sections[4][1])
        self.assertEqual(sections[4][2], 0x120)
        params = song_models.material_params(rebuilt)
        self.assertIn(key_models.SMALL_KEY_MAT, params)


if __name__ == '__main__':
    unittest.main()
