"""Poe soul ghostly auras, progression-item glow/light effects, and xlink.clone_user."""
import os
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
from oot_rando.patching import fake_traps, item_effects, key_adapter, song_models, soul_adapter

NUP = os.environ.get('OOT_NUP')


class EffectPolicyUnitTests(unittest.TestCase):
    def test_soul_auras_distinguish_bosses_from_monsters_and_regions(self):
        for boss in ('Gohma', 'KingDodongo', 'Barinade', 'PhantomGanon',
                     'Volvagia', 'Morpha', 'BongoBongo', 'Twinrova'):
            self.assertEqual(item_effects.soul_effect_user('Item_Soul_' + boss), item_effects.SOUL_BOSS_USER)
        for non_boss in ('Stalfos', 'IronKnuckle', 'Wallmaster', 'Reg_Deku'):
            self.assertEqual(item_effects.soul_effect_user('Item_Soul_' + non_boss), item_effects.SOUL_POE_USER)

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
        for user in RANDO_GLOW_USERS:
            self.assertTrue(glows_by_itself('Item_Hookshot', user))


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
        self.assertEqual(len(after.hashes), len(before.hashes) + 3)
        self.assertEqual(list(after.hashes), sorted(after.hashes))
        self.assertEqual(native[before.condition_pos:], patched[after.condition_pos:])
        for name_hash, start in zip(before.hashes, before.offsets):
            moved = after.offsets[after.hashes.index(name_hash)]
            self.assertEqual(native[start:before.ends[start]], patched[moved:after.ends[moved]])

        # Wait and GetDemo carry the exact donor Poe / Big Poe / Spiritual Stone effect trees.
        for user_name, donor in (
            (item_effects.SOUL_POE_USER, item_effects.POE_ELINK_SOURCE),
            (item_effects.SOUL_BOSS_USER, item_effects.BIG_POE_ELINK_SOURCE),
            (item_effects.ITEM_GLOW_USER, item_effects.STONE_LIGHT_SOURCE),
        ):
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
            xlink.call_tree(with_shell, item_effects.SOUL_POE_USER, ('Wait',)),
            xlink.call_tree(native, item_effects.POE_ELINK_SOURCE, ('Wait',)),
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

        actors = ['Item_Soul_Stalfos', 'Item_Soul_Gohma', 'Item_BossKey_ForestTemple',
                  'Item_Map_ForestTemple', 'Item_Melody_SunSong']
        used = item_effects.apply_pouch_effects(
            lambda p: modified[p] if p in modified else self.read_raw(p), modified, new, actors)
        self.assertEqual(used, set(RANDO_GLOW_USERS))

        rows = {r['__RowId']: r for r in codec.load(modified[song_models.ACTOR_INFO])['root']}
        self.assertEqual(rows['Item_Soul_Stalfos']['ELinkUserName'], item_effects.SOUL_POE_USER)
        self.assertEqual(rows['Item_Soul_Gohma']['ELinkUserName'], item_effects.SOUL_BOSS_USER)
        self.assertEqual(rows['Item_BossKey_ForestTemple']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        self.assertEqual(rows['Item_Melody_SunSong']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        self.assertNotEqual(rows['Item_Map_ForestTemple'].get('ELinkUserName'), item_effects.ITEM_GLOW_USER)

        # Soul pack carries both Item_Common_Animation (spin) and Obj_Spirit_Poe_Animation.
        stalfos_pack = sarc(new['Pack/Actor/Item_Soul_Stalfos.pack.zs'][0])
        stalfos_comp = resolve_components(stalfos_pack, 'Item_Soul_Stalfos', codec)
        anim_res = codec.load(stalfos_pack[stalfos_comp['AnimationRef'][1:]])['root']['AnimationResources']
        self.assertEqual(
            [r['ModelProjectName'] for r in anim_res],
            ['Item_Common_Animation', 'Obj_Spirit_Poe_Animation'],
        )

        # Derived world/drop pickups inherit soul auras and attach Rando_Item_Glow on major items only.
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
            WORLD_PREFIX + 'Item_Hookshot',
            DROP_PREFIX + 'Item_Stone_Forest',
            DROP_PREFIX + 'TBox_DekuNutBundle',
        ]
        derived_packs = {f'Pack/Actor/{d}.pack.zs': build_pack(d, read_pack, codec) for d in derived_list}
        tables = {'ActorInfo': list(rows.values()),
                  'GameActorInfo': codec.load(modified['RSDB/GameActorInfo.Product.111.rstbl.byml.zs'])['root'],
                  'PouchActorInfo': codec.load(modified['RSDB/PouchActorInfo.Product.111.rstbl.byml.zs'])['root']}
        from oot_rando.game.item_forms import add_rsdb_rows
        add_rsdb_rows(tables, derived_list)
        item_effects.apply_world_major_effects(derived_packs, tables['ActorInfo'], derived_list, [])
        by_id = {r['__RowId']: r for r in tables['ActorInfo']}

        self.assertEqual(by_id[WORLD_PREFIX + 'Item_Soul_Stalfos']['ELinkUserName'], item_effects.SOUL_POE_USER)
        # Underwater boss soul keeps its own Rando_Soul_Boss aura instead of falling back to Obj_Token_Gold.
        self.assertEqual(
            by_id[underwater_actor(WORLD_PREFIX + 'Item_Soul_Gohma')]['ELinkUserName'],
            item_effects.SOUL_BOSS_USER,
        )
        self.assertEqual(by_id[WORLD_PREFIX + 'Item_Hookshot']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        self.assertEqual(by_id[DROP_PREFIX + 'Item_Stone_Forest']['ELinkUserName'], item_effects.ITEM_GLOW_USER)
        # Native cutscene Spiritual Stone keeps its own ELinkUserName untouched!
        self.assertEqual(by_id['Item_Stone_Forest']['ELinkUserName'], 'Item_Stone_Forest')
        # Minor drop stays without Rando_Item_Glow.
        self.assertNotEqual(
            by_id[DROP_PREFIX + 'TBox_DekuNutBundle'].get('ELinkUserName'),
            item_effects.ITEM_GLOW_USER,
        )


if __name__ == '__main__':
    unittest.main()
