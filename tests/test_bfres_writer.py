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

    def _assert_runtime_slots_and_disjoint_sec0(self, label, bfres, ext_strings):
        rlt = struct.unpack_from('<I', bfres, 0x18)[0]
        sec0_sz = struct.unpack_from('<I', bfres, rlt + 0x10 + 0x0C)[0]
        fmdl = struct.unpack_from('<Q', bfres, 0x28)[0]
        fvtx0, fshp0, _, fmat0 = struct.unpack_from('<4Q', bfres, fmdl + 0x20)
        fvtx_c, fshp_c, fmat_c = struct.unpack_from('<3H', bfres, fmdl + 0x68)
        binfo = struct.unpack_from('<Q', bfres, 0xB0)[0]

        ranges = [
            (0, 0xF0, 'FRES_hdr'),
            (fmdl, fmdl + 0x78, 'FMDL'),
            (binfo, binfo + 0x20, 'BufferInfo'),
            (fvtx0, fvtx0 + fvtx_c * 0x58, 'FVTX_arr'),
            (fshp0, fshp0 + fshp_c * 0x60, 'FSHP_arr'),
            (fmat0, fmat0 + fmat_c * 0xB0, 'FMAT_arr'),
        ]
        for i in range(fvtx_c):
            fv = fvtx0 + i * 0x58
            acnt, vbc = bfres[fv + 0x4C], bfres[fv + 0x4D]
            aarr, adic, _, p20, p28, p30, p38 = struct.unpack_from('<7Q', bfres, fv + 8)
            ranges.extend([
                (aarr, aarr + acnt * 16, f'FVTX[{i}].attrs'),
                (adic, adic + 8 + (acnt + 1) * 16, f'FVTX[{i}].adic'),
                (p20, p20 + 0x48 * vbc, f'FVTX[{i}].pVertexBuffer(RT)'),
                (p28, p28 + 0x08 * vbc, f'FVTX[{i}].pVertexBufferArray(RT)'),
                (p30, p30 + 16 * vbc, f'FVTX[{i}].sz_info'),
                (p38, p38 + 16 * vbc, f'FVTX[{i}].st_info'),
            ])
            self.assertEqual(bfres[p20:p20 + 0x48 * vbc], bytes(0x48 * vbc), label)
            self.assertEqual(bfres[p28:p28 + 0x08 * vbc], bytes(0x08 * vbc), label)

        for i in range(fshp_c):
            fs = fshp0 + i * 0x60
            mcnt = bfres[fs + 0x5B]
            scnt = struct.unpack_from('<H', bfres, fs + 0x58)[0]
            marr, skin_p = struct.unpack_from('<2Q', bfres, fs + 0x18)
            bbox_p, rad_p = struct.unpack_from('<2Q', bfres, fs + 0x38)
            sphere_cnt = max(1, scnt)
            ranges.append((marr, marr + mcnt * 0x38, f'FSHP[{i}].marr'))
            if skin_p and scnt:
                ranges.append((skin_p, skin_p + scnt * 2, f'FSHP[{i}].skin'))
            ranges.append((bbox_p, bbox_p + 24, f'FSHP[{i}].bbox0'))
            ranges.append((rad_p, rad_p + sphere_cnt * 16, f'FSHP[{i}].spheres'))
            spheres = struct.unpack_from(f'<{sphere_cnt * 4}f', bfres, rad_p)
            self.assertGreater(spheres[3], 0.0, label)
            for m in range(mcnt):
                ms = marr + m * 0x38
                sub_p, _, ib_rt, ib_sz = struct.unpack_from('<4Q', bfres, ms)
                sub_cnt = struct.unpack_from('<I', bfres, ms + 0x34)[0]
                ranges.extend([
                    (sub_p, sub_p + sub_cnt * 8, f'Mesh[{i},{m}].subs'),
                    (ib_rt, ib_rt + 0x48, f'Mesh[{i},{m}].pIndexBuffer(RT)'),
                    (ib_sz, ib_sz + 16, f'Mesh[{i},{m}].ib_sz'),
                ])
                self.assertEqual(bfres[ib_rt:ib_rt + 0x48], bytes(0x48), label)

        for m in range(fmat_c):
            fm = fmat0 + m * 0xB0
            self.assertEqual(
                struct.unpack_from('<H', bfres, fm + 0xA0)[0], m,
                f'{label}: FMAT[{m}].sectionIndex mismatch',
            )
            tcnt, scnt = bfres[fm + 0xA2], bfres[fm + 0xA3]
            p18, p20, p28, p30 = struct.unpack_from('<4Q', bfres, fm + 0x18)
            p80, _, p90, p98 = struct.unpack_from('<4Q', bfres, fm + 0x80)
            if tcnt:
                ranges.extend([
                    (p18, p18 + 8 * tcnt, f'FMAT[{m}].tex_rt(RT)'),
                    (p20, p20 + 8 * tcnt, f'FMAT[{m}].tex_names'),
                    (p98, p98 + 8 * tcnt, f'FMAT[{m}].tex_slots(RT)'),
                ])
                self.assertEqual(bfres[p18:p18 + 8 * tcnt], bytes(8 * tcnt), label)
                self.assertEqual(bfres[p98:p98 + 8 * tcnt], b'\xff' * (8 * tcnt), label)
            if scnt:
                ranges.extend([
                    (p28, p28 + 0x78 * scnt, f'FMAT[{m}].samp_rt(RT)'),
                    (p30, p30 + 0x20 * scnt, f'FMAT[{m}].samp_info'),
                    (p90, p90 + 8 * scnt, f'FMAT[{m}].samp_slots(RT)'),
                ])
                self.assertEqual(bfres[p28:p28 + 0x78 * scnt], bytes(0x78 * scnt), label)
                self.assertEqual(bfres[p90:p90 + 8 * scnt], b'\xff' * (8 * scnt), label)
            if p80:
                ranges.append((p80, p80 + 0x18, f'FMAT[{m}].rt80(RT)'))
                self.assertEqual(bfres[p80:p80 + 0x18], bytes(0x18), label)

        ranges.sort()
        for a, b in zip(ranges, ranges[1:]):
            if a[1] > b[0]:
                if '(RT)' not in a[2] and '(RT)' not in b[2] and a[0] == b[0] and a[1] == b[1]:
                    continue
                self.fail(f'{label}: overlapping sec0 ranges {a} vs {b}')
        self.assertLessEqual(ranges[-1][1], sec0_sz, label)
        bfres_writer.resolve_external_shader_dicts(bfres, ext_strings)

    def test_all_custom_souls_keyring_bosskeys_and_harps_have_disjoint_0x48_runtime_buffers(self):
        ext_strings = self.read_raw(song_models.SHADER_NAMES)
        poe = self.read_raw(soul_models.POE_MODEL)
        for mesh_id in sorted(soul_models.MESH_DONORS):
            with self.subTest(soul=mesh_id):
                built, _, _, _ = soul_models.build_soul_model(self.read_raw, mesh_id, poe)
                self._assert_runtime_slots_and_disjoint_sec0(f'Soul_{mesh_id}', built, ext_strings)

        keys = song_models.shader_keys(ext_strings)
        kr, _, _ = key_models.well_keyring_model(self.read_raw(key_models.SMALL_KEY_MODEL), keys)
        self._assert_runtime_slots_and_disjoint_sec0('Keyring_Well', kr, ext_strings)

        bk_native = self.read_raw(key_models.BOSS_KEY_MODEL)
        for folder in sorted(key_models.BOSS_KEY_SPECS):
            with self.subTest(boss_key=folder):
                self._assert_runtime_slots_and_disjoint_sec0(
                    f'BossKey_{folder}', key_models.boss_key_model(bk_native, keys, folder), ext_strings)

        harp_native = self.read_raw(song_models.HARP_MODEL)
        for _actor, stem in sorted(song_models.SONG_HARPS.items()):
            with self.subTest(harp=stem):
                self._assert_runtime_slots_and_disjoint_sec0(
                    f'Harp_{stem}', song_models.emblem_harp(harp_native, stem), ext_strings)


if __name__ == '__main__':
    unittest.main()
