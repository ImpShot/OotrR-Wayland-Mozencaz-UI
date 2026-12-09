"""Poe soul ghostly auras, progression-item glow/light effects, and xlink.clone_user."""
import os
import struct
import unittest

import _src_path  # noqa: F401
from oot_rando.formats import byml_codec as codec, xlink
from oot_rando.formats.inspect_resources import decompress, sarc
from oot_rando.game.item_forms import (
    DROP_PREFIX,
    RANDO_GLOW_USERS,
    WORLD_PREFIX,
    build_pack,
    glows_by_itself,
    resolve_components,
    underwater_actor,
)
from oot_rando.patching import (
    fake_traps,
    item_effects,
    key_adapter,
    song_models,
    soul_adapter,
)

NUP = os.environ.get('OOT_NUP')


class EffectPolicyUnitTests(unittest.TestCase):
    def test_soul_auras_distinguish_bosses_from_monsters_and_regions(self):
        for boss in ('Gohma', 'KingDodongo', 'Barinade', 'PhantomGanon',
                     'Volvagia', 'Morpha', 'BongoBongo', 'Twinrova'):
            self.assertEqual(item_effects.soul_effect_user('Item_Soul_' + boss), item_effects.SOUL_BOSS_USER)
        for non_boss in ('Stalfos', 'IronKnuckle', 'Wallmaster', 'Reg_Deku'):
            self.assertEqual(item_effects.soul_effect_user('Item_Soul_' + non_boss), item_effects.SOUL_POE_USER)

    def test_forge_parts_receive_dedicated_purple_poe_aura(self):
        sample_part = 'Item_Part_TestShard'
        self.assertTrue(sample_part.startswith('Item_Part_'))
        self.assertEqual(item_effects.generated_effect_user(sample_part), item_effects.FORGE_POE_USER)
        self.assertFalse(item_effects.is_major_world_pickup(sample_part))

    def test_progression_items_selected_and_traps_maps_minors_excluded(self):
        for major in ('Item_BossKey_ForestTemple', 'Item_KeyRing_Well', 'Item_Melody_SunSong',
                      'Item_Prog_Hookshot_1', 'Item_AP_01234567', 'Item_Rando_MasterSword'):
            self.assertEqual(item_effects.generated_effect_user(major), item_effects.ITEM_GLOW_USER, major)
        for non_glow in ('Item_Trap_Bow', 'Item_Map_ForestTemple', 'Item_Compass_Deku', 'Item_Hookshot'):
            self.assertIsNone(item_effects.generated_effect_user(non_glow), non_glow)

        for world_major in ('Item_Hookshot', 'Item_Stone_Forest', 'Item_Medal_Shadow',
                            'Item_BossKey_FireTemple', 'Item_KeyRing_ForestTemple', 'Item_Melody_TimeSong'):
            self.assertTrue(item_effects.is_major_world_pickup(world_major), world_major)
        for world_excluded in ('Item_Trap_Hookshot', 'Item_Map_WaterTemple', 'Item_Compass_FireTemple',
                               'Obj_Heart_Piece', 'Item_Token_Gold', 'TBox_Rupee_Green', 'Item_BombBundle_Small'):
            self.assertFalse(item_effects.is_major_world_pickup(world_excluded), world_excluded)

    def test_rando_glow_users_count_as_self_glowing_underwater(self):
        self.assertEqual(
            RANDO_GLOW_USERS,
            ('Rando_Soul_Poe', 'Rando_Soul_Boss', 'Rando_Forge_Poe', 'Rando_Item_Glow'),
        )
        for user in RANDO_GLOW_USERS:
            self.assertTrue(glows_by_itself('Item_Hookshot', user))

    def test_soul_and_forge_aura_strength_matches_904e5d5_and_color_targets(self):
        # Exact commit 904e5d5 flame strength preserved for Enemy/Regional Souls, Boss Souls, and Forge Drops.
        for params, expected_strength in (
            (item_effects.SOUL_POE_PARAMS, {'Scale': 0.88, 'Alpha': 0.82, 'EmissionRate': 0.90}),
            (item_effects.SOUL_BOSS_PARAMS, {'Scale': 0.92, 'Alpha': 0.85, 'EmissionRate': 0.92}),
            (item_effects.FORGE_POE_PARAMS, {'Scale': 0.88, 'Alpha': 0.82, 'EmissionRate': 0.90}),
        ):
            for key, val in expected_strength.items():
                self.assertEqual(params[key], val)
        # Enemy/Regional Souls shift Flat Poe to azure blue.
        self.assertEqual(item_effects.SOUL_POE_PARAMS['Red'], 0.0)
        self.assertLess(item_effects.SOUL_POE_PARAMS['Green'], 0.5)
        self.assertGreater(item_effects.SOUL_POE_PARAMS['Blue'], 4.0)
        # Boss Souls trim Sharp Poe's blue channel for pure scarlet red without touching R/G.
        self.assertNotIn('Red', item_effects.SOUL_BOSS_PARAMS)
        self.assertNotIn('Green', item_effects.SOUL_BOSS_PARAMS)
        self.assertLess(item_effects.SOUL_BOSS_PARAMS['Blue'], 0.5)
        # Forge quest drops keep default purple with zero RGB overrides.
        self.assertEqual(set(item_effects.FORGE_POE_PARAMS), {'Scale', 'Alpha', 'EmissionRate'})


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class EffectGameTests(unittest.TestCase):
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

    def test_elink_clone_and_grafts_preserve_all_existing_users_and_compose_with_traps(self):
        native = self.read_raw(item_effects.ELINK_PATH)
        patched = item_effects.patch_elink_table(native, RANDO_GLOW_USERS)
        # Idempotent when applied again.
        self.assertEqual(item_effects.patch_elink_table(patched, RANDO_GLOW_USERS), patched)

        before, after = xlink.Xlink(native), xlink.Xlink(patched)
        self.assertEqual(len(after.hashes), len(before.hashes) + len(RANDO_GLOW_USERS))
        self.assertEqual(list(after.hashes), sorted(after.hashes))
        self.assertEqual(native[before.condition_pos:], patched[after.condition_pos:])
        for name_hash, start in zip(before.hashes, before.offsets):
            moved = after.offsets[after.hashes.index(name_hash)]
            self.assertEqual(native[start:before.ends[start]], patched[moved:after.ends[moved]])

        # Wait and GetDemo carry the donor Flat Poe / Sharp Poe / Poe / Spiritual Stone effect trees;
        # Soul & Forge auras apply ELink2 float overrides while Rando_Item_Glow stays verbatim.
        for user_name, donor in item_effects.EFFECT_BANK_SOURCES:
            tune = item_effects.SOUL_EFFECT_PARAMS.get(user_name)
            if tune:
                donor_struct = xlink.call_structure(native, donor, ('Wait',), strip_params=tuple(tune))
                for slot in ('Wait', 'GetDemo'):
                    self.assertEqual(
                        xlink.call_structure(patched, user_name, (slot,), strip_params=tuple(tune)),
                        donor_struct,
                    )
                    leaves = xlink.leaf_float_params(patched, user_name, (slot,), tuple(tune))
                    self.assertTrue(leaves)
                    for _leaf_key, got in leaves:
                        for pname, expected in tune.items():
                            self.assertAlmostEqual(got[pname], expected, places=5)
                # Vanilla Poe / Sharp Poe / Flat Poe enemy calls remain unmodified.
                for _leaf_key, got in xlink.leaf_float_params(patched, donor, ('Wait',), tuple(tune)):
                    for pname in tune:
                        self.assertIsNone(got[pname])
            else:
                donor_wait = xlink.call_tree(native, donor, ('Wait',))
                for slot in ('Wait', 'GetDemo'):
                    self.assertEqual(xlink.call_tree(patched, user_name, (slot,)), donor_wait)

        # Composes cleanly after child_ice_shell (fake_traps).
        with_shell = item_effects.patch_elink_table(fake_traps.child_ice_shell(native), RANDO_GLOW_USERS)
        self.assertEqual(
            xlink.call_tree(with_shell, fake_traps.CHILD_EFFECTS, ('Condition_Frozen',)),
            xlink.call_tree(fake_traps.child_ice_shell(native), fake_traps.CHILD_EFFECTS, ('Condition_Frozen',)),
        )
        self.assertEqual(
            xlink.call_structure(
                with_shell, item_effects.SOUL_POE_USER, ('Wait',),
                strip_params=tuple(item_effects.SOUL_POE_PARAMS),
            ),
            xlink.call_structure(
                native, item_effects.FLAT_POE_ELINK_SOURCE, ('Wait',),
                strip_params=tuple(item_effects.SOUL_POE_PARAMS),
            ),
        )

    def test_pouch_and_world_effects_attach_spin_and_leave_cutscene_and_trap_actors_alone(self):
        soul_items = ['Soul (Stalfos)', 'Soul (Gohma)']
        modified, new = soul_adapter.build_soul_files(self.read_raw, soul_items, ())
        key_recs = key_adapter.key_records(['Boss Key (Forest Temple)', 'Map (Forest Temple)'])
        kmod, knew = key_adapter.build_key_files(
            lambda p: modified[p] if p in modified else self.read_raw(p), key_recs, ())
        modified.update(kmod)
        new.update(knew)
        smod, snew = song_models.build_files(
            lambda p: modified[p] if p in modified else self.read_raw(p), ['Item_Melody_SunSong'])
        modified.update(smod)
        new.update(snew)
        part_actor = 'Item_Part_TestShard'
        part_specs = [{
            'actor': part_actor,
            'model': 'Obj_Spirit_Poe',
            'event_name': 'RandoPart_TestShard.event.root',
            'event_member': 'AI/RandoPart_TestShard.event.root.ainb',
            'event_ain': 'Work/AI/Root/Event/RandoPart_TestShard.event.root.ain',
            'texts': (lambda _lang: {
                'Name': 'Test Shard',
                'Caption': 'Test Shard',
                'GetMessage': 'You got a Test Shard!',
                'GetCaption': 'Test Shard',
            }),
        }]
        fmod, fnew = soul_adapter.build_item_files(
            lambda p: modified[p] if p in modified else self.read_raw(p),
            part_specs,
            (),
        )
        modified.update(fmod)
        new.update(fnew)

        actors = ['Item_Soul_Stalfos', 'Item_Soul_Gohma', part_actor,
                  'Item_BossKey_ForestTemple', 'Item_Map_ForestTemple', 'Item_Melody_SunSong']
        used = item_effects.apply_pouch_effects(
            lambda p: modified[p] if p in modified else self.read_raw(p), modified, new, actors)
        self.assertEqual(used, set(RANDO_GLOW_USERS))

        rows = {r['__RowId']: r for r in codec.load(modified[song_models.ACTOR_INFO])['root']}
        self.assertEqual(rows['Item_Soul_Stalfos']['ELinkUserName'], item_effects.SOUL_POE_USER)
        self.assertEqual(rows['Item_Soul_Gohma']['ELinkUserName'], item_effects.SOUL_BOSS_USER)
        self.assertEqual(rows[part_actor]['ELinkUserName'], item_effects.FORGE_POE_USER)
        self.assertEqual(rows['Item_BossKey_ForestTemple']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        self.assertEqual(rows['Item_Melody_SunSong']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        self.assertNotEqual(rows['Item_Map_ForestTemple'].get('ELinkUserName'), item_effects.ITEM_GLOW_USER)

        # Soul and Forge part packs carry both Item_Common_Animation (spin) and Obj_Spirit_Poe_Animation.
        for poe_actor in ('Item_Soul_Stalfos', part_actor):
            poe_pack = sarc(new[f'Pack/Actor/{poe_actor}.pack.zs'][0])
            poe_comp = resolve_components(poe_pack, poe_actor, codec)
            anim_res = codec.load(poe_pack[poe_comp['AnimationRef'][1:]])['root']['AnimationResources']
            self.assertEqual(
                [r['ModelProjectName'] for r in anim_res],
                ['Item_Common_Animation', 'Obj_Spirit_Poe_Animation'],
                poe_actor,
            )

        # Derived world/drop/underwater/repeatable pickups inherit soul & forge auras and attach
        # Rando_Item_Glow on major items only.
        def read_pack(name):
            p = f'Pack/Actor/{name}.pack.zs'
            if p in new:
                return sarc(new[p][0])
            if p in modified:
                return sarc(modified[p])
            return sarc(self.read_raw(p)) if p in self.members else None

        derived_list = [
            WORLD_PREFIX + 'Item_Soul_Stalfos',
            underwater_actor(WORLD_PREFIX + 'Item_Soul_Gohma'),
            WORLD_PREFIX + part_actor,
            DROP_PREFIX + part_actor,
            underwater_actor(WORLD_PREFIX + part_actor),
            WORLD_PREFIX + 'Item_Hookshot',
            DROP_PREFIX + 'Item_Stone_Forest',
            DROP_PREFIX + 'TBox_DekuNutBundle',
        ]
        derived_packs = {f'Pack/Actor/{d}.pack.zs': build_pack(d, read_pack, codec) for d in derived_list}
        rep_actor = 'Obj_RandoOnce_deadbeef00000001'
        rep_base_pack, rep_tmpl = derived_packs[f'Pack/Actor/{DROP_PREFIX}{part_actor}.pack.zs']
        rep_files = dict(sarc(rep_base_pack))
        rep_files[f'Actor/{rep_actor}.engine__actor__ActorParam.bgyml'] = rep_files.pop(
            f'Actor/{DROP_PREFIX}{part_actor}.engine__actor__ActorParam.bgyml',
        )
        derived_packs[f'Pack/Actor/{rep_actor}.pack.zs'] = (codec.build_sarc(rep_files), rep_tmpl)
        tables = {'ActorInfo': list(rows.values()),
                  'GameActorInfo': codec.load(modified['RSDB/GameActorInfo.Product.111.rstbl.byml.zs'])['root'],
                  'PouchActorInfo': codec.load(modified['RSDB/PouchActorInfo.Product.111.rstbl.byml.zs'])['root']}
        from oot_rando.game.item_forms import add_rsdb_rows
        add_rsdb_rows(tables, derived_list)
        tables['ActorInfo'].append({'__RowId': rep_actor, 'ELinkUserName': item_effects.ITEM_GLOW_USER})
        repeatable_records = [{'kind': 'pickup', 'actor': rep_actor, 'canonical': part_actor}]
        used_world = item_effects.apply_world_major_effects(
            derived_packs, tables['ActorInfo'], derived_list, repeatable_records,
        )
        self.assertEqual(used_world, set(RANDO_GLOW_USERS))
        by_id = {r['__RowId']: r for r in tables['ActorInfo']}

        self.assertEqual(by_id[WORLD_PREFIX + 'Item_Soul_Stalfos']['ELinkUserName'], item_effects.SOUL_POE_USER)
        # Underwater boss soul keeps its own Rando_Soul_Boss aura instead of falling back to Obj_Token_Gold.
        self.assertEqual(
            by_id[underwater_actor(WORLD_PREFIX + 'Item_Soul_Gohma')]['ELinkUserName'],
            item_effects.SOUL_BOSS_USER,
        )
        for forge_derived in (
            WORLD_PREFIX + part_actor,
            DROP_PREFIX + part_actor,
            underwater_actor(WORLD_PREFIX + part_actor),
            rep_actor,
        ):
            self.assertEqual(by_id[forge_derived]['ELinkUserName'], item_effects.FORGE_POE_USER, forge_derived)
        self.assertEqual(by_id[WORLD_PREFIX + 'Item_Hookshot']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        self.assertEqual(by_id[DROP_PREFIX + 'Item_Stone_Forest']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        # Native cutscene Spiritual Stone keeps its own ELinkUserName untouched!
        self.assertEqual(by_id['Item_Stone_Forest']['ELinkUserName'], 'Item_Stone_Forest')
        # Minor drop stays without Rando_Item_Glow.
        self.assertNotEqual(
            by_id[DROP_PREFIX + 'TBox_DekuNutBundle'].get('ELinkUserName'),
            item_effects.ITEM_GLOW_USER,
        )

    def test_effect_banks_effect_file_info_and_restbl_registration(self):
        banks = item_effects.build_effect_banks(self.read_raw, RANDO_GLOW_USERS)
        expected_pairs = (
            ('Effect/Rando_Soul_Poe.Nin_Ounce_NVN2.vsetb.byml.zs',
             'Effect/Obj_Spirit_PoeFlat.Nin_Ounce_NVN2.vsetb.byml.zs'),
            ('Effect/Rando_Soul_Boss.Nin_Ounce_NVN2.vsetb.byml.zs',
             'Effect/Obj_Spirit_PoeSharp.Nin_Ounce_NVN2.vsetb.byml.zs'),
            ('Effect/Rando_Forge_Poe.Nin_Ounce_NVN2.vsetb.byml.zs',
             'Effect/Obj_Spirit_Poe.Nin_Ounce_NVN2.vsetb.byml.zs'),
            ('Effect/Rando_Item_Glow.Nin_Ounce_NVN2.vsetb.byml.zs',
             'Effect/Obj_TimeTemple_SpiritStone_A_01.Nin_Ounce_NVN2.vsetb.byml.zs'),
        )
        self.assertEqual(set(banks), {dst for dst, _ in expected_pairs})
        for dst, donor in expected_pairs:
            raw_bytes, template_path = banks[dst]
            self.assertEqual(template_path, donor)
            self.assertEqual(raw_bytes, self.read_raw(donor))
            self.assertGreater(len(raw_bytes), 0)

        # Empty / unrelated users produce no banks.
        self.assertEqual(item_effects.build_effect_banks(self.read_raw, ()), {})
        self.assertEqual(item_effects.build_effect_banks(self.read_raw, ('Obj_Token_Gold',)), {})

        # EffectFileInfo registers all 4 users in BinaryDict and EsetbList idempotently.
        base_efi = self.read_raw(item_effects.EFFECT_FILE_INFO_PATH)
        patched_efi = item_effects.patch_effect_file_info(base_efi, RANDO_GLOW_USERS)
        self.assertEqual(item_effects.patch_effect_file_info(patched_efi, RANDO_GLOW_USERS), patched_efi)
        base_root = codec.load(base_efi)['root']
        patched_root = codec.load(patched_efi)['root']
        self.assertEqual(len(patched_root['BinaryDict']), len(base_root['BinaryDict']) + len(RANDO_GLOW_USERS))
        self.assertEqual(len(patched_root['EsetbList']), len(base_root['EsetbList']) + len(RANDO_GLOW_USERS))
        for user in RANDO_GLOW_USERS:
            self.assertEqual(patched_root['BinaryDict'][user], user)
            self.assertIn(user, patched_root['EsetbList'])

        # RESTBL update registers all 4 .vsetb banks and bumped EffectFileInfo size.
        from oot_rando.patching.randomize_kokiri import RESTBL
        from oot_rando.randomizer.randomizer_core import add_resources, allocation, grow_resources
        base_rstb = self.read_raw(RESTBL)
        new_sizes = {dst: len(raw_bytes) for dst, (raw_bytes, _) in banks.items()}
        growths = {item_effects.EFFECT_FILE_INFO_PATH: max(0, len(patched_efi) - len(base_efi))}
        updated_rstb, _ = grow_resources(base_rstb, growths)
        updated_rstb, _ = add_resources(updated_rstb, new_sizes)
        for dst, (raw_bytes, _) in banks.items():
            alloc = allocation(updated_rstb, dst)
            self.assertIsNotNone(alloc, dst)
            self.assertGreaterEqual(alloc, len(raw_bytes), dst)
        efi_alloc = allocation(updated_rstb, item_effects.EFFECT_FILE_INFO_PATH)
        self.assertIsNotNone(efi_alloc, item_effects.EFFECT_FILE_INFO_PATH)
        self.assertGreaterEqual(efi_alloc, len(patched_efi), item_effects.EFFECT_FILE_INFO_PATH)

    def test_donor_vsetb_effective_rgb_matches_red_boss_blue_enemy_purple_forge(self):
        def extract_ptcl_bin(raw):
            def u24(off):
                return int.from_bytes(raw[off:off + 3], 'little')
            def u32(off):
                return struct.unpack_from('<I', raw, off)[0]
            k_off = u32(4)
            keys = [
                raw[k_off + u32(k_off + 4 + 4 * i):raw.index(b'\0', k_off + u32(k_off + 4 + 4 * i))].decode()
                for i in range(u24(k_off + 1))
            ]
            r_off = u32(12)
            for i in range(u24(r_off + 1)):
                if keys[u24(r_off + 4 + 8 * i)] == 'PtclBin':
                    t = raw[r_off + 7 + 8 * i]
                    p = u32(r_off + 8 + 8 * i)
                    sz = u32(p)
                    hdr = 8 if t == 0xA2 else 4
                    return raw[p + hdr:p + hdr + sz]
            raise AssertionError('PtclBin not found in .vsetb')

        h_light = bytes.fromhex('18650e4e9b8fb2d1')

        def effective_point_light_rgb(user_name, donor_name):
            ptcl = extract_ptcl_bin(self.read_raw(item_effects.EFFECT_BANK_TEMPLATE.format(name=donor_name)))
            lp = ptcl.find(h_light)
            self.assertGreaterEqual(lp, 0, donor_name)
            r, g, b = struct.unpack_from('<3f', ptcl, lp + 16)
            p = item_effects.SOUL_EFFECT_PARAMS[user_name]
            return r * p.get('Red', 1.0), g * p.get('Green', 1.0), b * p.get('Blue', 1.0)

        boss_r, boss_g, boss_b = effective_point_light_rgb(
            item_effects.SOUL_BOSS_USER, item_effects.SHARP_POE_ELINK_SOURCE,
        )
        self.assertGreater(boss_r, 1.5)
        self.assertGreater(boss_r, boss_b * 10.0)
        self.assertGreater(boss_r, boss_g * 10.0)

        enemy_r, enemy_g, enemy_b = effective_point_light_rgb(
            item_effects.SOUL_POE_USER, item_effects.FLAT_POE_ELINK_SOURCE,
        )
        self.assertEqual(enemy_r, 0.0)
        self.assertGreater(enemy_b, 1.5)
        self.assertGreater(enemy_b, enemy_g * 3.0)

        forge_r, forge_g, forge_b = effective_point_light_rgb(
            item_effects.FORGE_POE_USER, item_effects.POE_ELINK_SOURCE,
        )
        self.assertGreater(forge_b, forge_r)
        self.assertGreater(forge_r, 1.5)
        self.assertLess(forge_g, 0.3)


if __name__ == '__main__':
    unittest.main()
