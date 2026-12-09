"""Dungeon boss key models and the Bottom of the Well key ring model."""
import os
import struct
import unittest

import _src_path  # noqa: F401
from oot_rando.formats import bfres_writer, byml_codec as codec
from oot_rando.formats.inspect_resources import decompress, sarc
from oot_rando.patching import key_adapter, key_models, song_models

NUP = os.environ.get('OOT_NUP')


def _text(name):
    raw = name.encode('ascii')
    return struct.pack('<H', len(raw)) + raw + b'\0'


class KeyAssetUnitTests(unittest.TestCase):
    def test_bundled_key_assets_are_valid_and_named_in_place(self):
        self.assertEqual(len(key_models.BOSS_KEY_SPECS), 6)
        seen_projects = set()
        seen_tints = set()
        for folder, (short, emc_name, colours) in key_models.BOSS_KEY_SPECS.items():
            with self.subTest(folder=folder):
                self.assertEqual(len(emc_name), len(key_models.NATIVE_BOSS_KEY_EMC))
                self.assertEqual(len(colours), 3)
                seen_projects.add(short)
                seen_tints.add(colours[0])
                raw = decompress((key_models.ASSETS / f'{emc_name}.bntx.zstd').read_bytes(), {})
                self.assertEqual(raw[:4], b'BNTX')
                self.assertIn(_text(emc_name), raw)
        self.assertEqual(len(seen_projects), 6)
        self.assertEqual(len(seen_tints), 6)

        pink = decompress((key_models.ASSETS / f'{key_models.WELL_PINK_TEX}.bntx.zstd').read_bytes(), {})
        self.assertEqual(pink[:4], b'BNTX')
        self.assertIn(_text(key_models.WELL_PINK_TEX), pink)

        mesh = decompress((key_models.ASSETS / 'Keyring_BottomOfTheWell.mesh.zstd').read_bytes(), {})
        materials, shapes, lo, hi = bfres_writer.load_mesh_pack(mesh)
        self.assertEqual(len(shapes), 12)
        self.assertEqual(set(materials), {
            'Mt_Obj_Dungeon_SmallKey',
            'Mt_Keyring_BottomOfTheWell_Rose',
            'Mt_Keyring_Silver_Ring',
            'Mt_Pendant_Dark_Silver',
        })
        self.assertGreaterEqual(lo[1], -0.02)
        self.assertGreater(hi[1], 0.3)

    def test_other_seven_keyrings_and_maps_stay_untouched(self):
        other_rings = [
            key_adapter.ring_actor(f) for f in key_adapter.RING_DUNGEONS if f != 'BottomOfTheWell'
        ]
        self.assertEqual(len(other_rings), 7)
        self.assertNotIn(key_models.WELL_RING_ACTOR, other_rings)
        modified, packs, resources = key_models.build_files(
            lambda p: (_ for _ in ()).throw(AssertionError('Unexpected read: ' + p)),
            lambda a: (_ for _ in ()).throw(AssertionError('Unexpected pack read: ' + a)),
            other_rings + ['Item_Map_ForestTemple', 'Item_Compass_Deku'],
        )
        self.assertEqual((modified, packs, resources), ({}, {}, {}))


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class KeyModelGameTests(unittest.TestCase):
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

    def test_boss_keys_and_well_keyring_build_while_other_keyrings_keep_native_model(self):
        items = (
            [key_adapter.ring_item(f) for f in key_adapter.RING_DUNGEONS]
            + [f'Boss Key ({key_adapter.FOLDER_DUNGEON[f]})' for f in key_adapter.TRACKED_BOSS_KEYS]
        )
        records = key_adapter.key_records(items)
        base_mod, base_new = key_adapter.build_key_files(self.read_raw, records, ())
        kmod_mod, kmod_packs, kmod_res = key_models.build_files(
            lambda p: base_mod[p] if p in base_mod else self.read_raw(p),
            lambda a: base_new[f'Pack/Actor/{a}.pack.zs'][0],
            [r['actor'] for r in records],
        )
        keys = song_models.shader_keys(self.read_raw(song_models.SHADER_NAMES))
        native_bk = self.read_raw(key_models.BOSS_KEY_MODEL)

        # 6 Boss Keys: in-place tinted & Emc-remapped copies of Item_Dungeon_BossKey.
        for folder, (_, emc_name, colours) in key_models.BOSS_KEY_SPECS.items():
            actor = key_adapter.boss_actor(folder)
            project = key_models.boss_key_project(folder)
            model_path = f'Model/{project}.{key_models.BOSS_KEY_FMDB}.bfres.zs'
            self.assertNotIn(model_path, self.members)
            model_bytes, tmpl = kmod_res[model_path]
            self.assertEqual((len(model_bytes), tmpl), (len(native_bk), key_models.BOSS_KEY_MODEL))
            self.assertIn(_text(emc_name), model_bytes)
            self.assertNotIn(_text(key_models.NATIVE_BOSS_KEY_EMC), model_bytes)
            params = song_models.material_params(model_bytes)[key_models.BOSS_KEY_GEM_MAT]
            for pname, expected_rgba in zip(key_models.TINT_PARAMS, colours):
                actual = struct.unpack_from('<4f', model_bytes, params[keys[pname]][1])
                for a, b in zip(actual, expected_rgba):
                    self.assertAlmostEqual(a, b, places=5)
            pack = sarc(kmod_packs[f'Pack/Actor/{actor}.pack.zs'])
            minfo = codec.load(pack[f'Component/ModelInfo/{actor}.engine__component__ModelInfo.bgyml'])['root']
            self.assertEqual(minfo['FmdbName'], key_models.BOSS_KEY_FMDB)
            self.assertEqual(minfo['ModelProjectName'], project)

        # Bottom of the Well Key Ring: native BFRES 10.4 model with rose pendant texture.
        well_path = f'Model/{key_models.WELL_RING_PROJECT}.{key_models.SMALL_KEY_FMDB}.bfres.zs'
        self.assertNotIn(well_path, self.members)
        well_bytes, well_tmpl = kmod_res[well_path]
        self.assertEqual(well_tmpl, key_models.SMALL_KEY_MODEL)
        self.assertEqual(struct.unpack_from('<HBB', well_bytes, 0x0C), (0xFEFF, 12, 0))
        self.assertEqual(struct.unpack_from('<HH', well_bytes, 0xEC), (1, 2))
        well_fmdl = struct.unpack_from('<Q', well_bytes, 0x28)[0]
        self.assertNotEqual(struct.unpack_from('<Q', well_bytes, well_fmdl + 0x48)[0], 0)
        self.assertGreaterEqual(struct.unpack_from('<H', well_bytes, well_fmdl + 0x6E)[0], 1)
        self.assertEqual(struct.unpack_from('<H', well_bytes, well_fmdl + 0x70)[0], 0)
        well_pdicts = bfres_writer.resolve_external_shader_dicts(well_bytes, self.read_raw(song_models.SHADER_NAMES))
        self.assertTrue(well_pdicts)
        for pdict in well_pdicts:
            self.assertGreaterEqual(bfres_writer.lookup_resdic(pdict, 'gsys_material_id'), 0)
        # Cloned materials on Well KeyRing must NOT alias runtime pTextureArray (+0x18) or pTextureDescriptorSlot (+0x98).
        well_fmat0 = struct.unpack_from('<Q', well_bytes, well_fmdl + 0x38)[0]
        well_fmat_cnt = struct.unpack_from('<H', well_bytes, well_fmdl + 0x6C)[0]
        tex_rt_ptrs = []
        desc_rt_ptrs = []
        for mi in range(well_fmat_cnt):
            fm = well_fmat0 + mi * 0xB0
            if well_bytes[fm + 0xA2] > 0:
                tex_rt_ptrs.append(struct.unpack_from('<Q', well_bytes, fm + 0x18)[0])
                desc_rt_ptrs.append(struct.unpack_from('<Q', well_bytes, fm + 0x98)[0])
        self.assertEqual(len(set(tex_rt_ptrs)), len(tex_rt_ptrs))
        self.assertEqual(len(set(desc_rt_ptrs)), len(desc_rt_ptrs))
        well_mats = song_models.material_params(well_bytes)
        self.assertIn('Mt_Keyring_BottomOfTheWell_Rose', well_mats)
        self.assertIn(_text(key_models.WELL_PINK_TEX), well_bytes)

        # ActorInfo rows: Well ring & 6 Boss Keys updated; other 7 Key Rings keep Obj_Dungeon_SmallKey.
        rows = {r['__RowId']: r for r in codec.load(kmod_mod[song_models.ACTOR_INFO])['root']}
        self.assertEqual(rows[key_models.WELL_RING_ACTOR]['ModelProjectName'], key_models.WELL_RING_PROJECT)
        self.assertGreaterEqual(rows[key_models.WELL_RING_ACTOR]['InstanceHeapSize'], len(well_bytes) * 2 + 0x20000)
        for folder in key_adapter.RING_DUNGEONS:
            if folder == 'BottomOfTheWell':
                continue
            actor = key_adapter.ring_actor(folder)
            self.assertNotIn(f'Pack/Actor/{actor}.pack.zs', kmod_packs)
            self.assertEqual(rows[actor]['ModelProjectName'], key_models.SMALL_KEY_FMDB)
            self.assertEqual(rows[actor]['FmdbName'], key_models.SMALL_KEY_FMDB)


if __name__ == '__main__':
    unittest.main()
