"""Tests for Deku Seed / Normal Arrow SmallBagActor clearing and clean starting pouch."""
import _src_path  # noqa: F401
import os
import unittest

from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_resources import sarc
from oot_rando.patching import ammo_refills
from oot_rando.randomizer.randomizer_core import STARTING_ITEMS, starting_pouch_items

NUP = os.environ.get('OOT_NUP')


class AmmoRefillUnitTests(unittest.TestCase):
    def test_starting_items_do_not_include_weapon_bags_by_default(self):
        self.assertNotIn('Item_BulletBag_Small', STARTING_ITEMS)
        self.assertNotIn('Item_Quiver_Small', STARTING_ITEMS)
        self.assertIn('Pouch_Amiibo', STARTING_ITEMS)
        self.assertEqual(starting_pouch_items(None), list(STARTING_ITEMS))

    def test_starting_pouch_items_grants_bag_only_when_starting_with_weapon(self):
        with_ss = starting_pouch_items({'starting': [{'actor': 'Item_Range_SlingShot'}]})
        self.assertIn('Item_BulletBag_Small', with_ss)
        self.assertNotIn('Item_Quiver_Small', with_ss)

        with_bow = starting_pouch_items({'starting': [{'actor': 'Item_Range_Bow'}]})
        self.assertIn('Item_Quiver_Small', with_bow)
        self.assertNotIn('Item_BulletBag_Small', with_bow)

        # Never downgrades if a larger bag is already in starting inventory.
        with_big = starting_pouch_items({'starting': [
            {'actor': 'Item_Range_SlingShot'}, {'actor': 'Item_BulletBag_Medium'},
            {'actor': 'Item_Range_Bow'}, {'actor': 'Item_Quiver_Large'},
        ]})
        self.assertNotIn('Item_BulletBag_Small', with_big)
        self.assertNotIn('Item_Quiver_Small', with_big)

    def test_patch_table_clears_only_bullet_bag_and_quiver(self):
        raw = byml_codec.dump({
            'endian': '<', 'version': 7, 'root': [
                {'__RowId': 'Item_DekuSeed', 'SmallBagActor': 'Work/Actor/Item_BulletBag_Small.engine__actor__ActorParam.gyml'},
                {'__RowId': 'Item_Arrow_Normal', 'SmallBagActor': 'Work/Actor/Item_Quiver_Small.engine__actor__ActorParam.gyml'},
                {'__RowId': 'Item_Bomb', 'SmallBagActor': 'Work/Actor/Item_BombBag_Small.engine__actor__ActorParam.gyml'},
                {'__RowId': 'Item_DekuNut', 'SmallBagActor': 'Work/Actor/Item_NutBag_Small.engine__actor__ActorParam.gyml'},
                {'__RowId': 'Item_DekuStickBundle_Small', 'SmallBagActor': '', 'IsAbleToGetBagIfGet': False},
                {'__RowId': 'TBox_DekuNutBundle', 'SmallBagActor': '', 'IsAbleToGetBagIfGet': False},
                {'__RowId': 'Obj_DekuStick_GS', 'BundleActor': ammo_refills.STICK_BUNDLE_TARGET, 'BundleActorNum': 3},
                {'__RowId': 'Obj_DekuNut_GS', 'BundleActor': ammo_refills.NUT_BUNDLE_TARGET, 'BundleActorNum': 3},
                {'__RowId': 'Obj_RandoOnce_deadbeef', 'BundleActor': ammo_refills.STICK_BUNDLE_TARGET, 'BundleActorNum': 3},
                {'__RowId': 'Shop_RandoOnce_cafebabe', 'BundleActor': ammo_refills.NUT_BUNDLE_TARGET, 'BundleActorNum': 3},
                {'__RowId': 'Shop_DekuStickBundle_Medium', 'BundleActor': ammo_refills.STICK_BUNDLE_TARGET, 'BundleActorNum': 5},
                {'__RowId': 'Obj_DekuNut', 'SmallBagActor': ammo_refills.NUT_BAG_ACTOR},
            ],
        })
        patched = ammo_refills.patch_table(raw)
        rows = {r['__RowId']: r for r in byml_codec.load(patched)['root']}
        self.assertEqual(rows['Item_DekuSeed']['SmallBagActor'], '')
        self.assertEqual(rows['Item_Arrow_Normal']['SmallBagActor'], '')
        self.assertIn('Item_BombBag_Small', rows['Item_Bomb']['SmallBagActor'])
        self.assertIn('Item_NutBag_Small', rows['Item_DekuNut']['SmallBagActor'])
        for rid in ('Item_DekuStickBundle_Small', 'Obj_DekuStick_GS', 'Obj_RandoOnce_deadbeef', 'Shop_DekuStickBundle_Medium'):
            self.assertEqual(rows[rid]['SmallBagActor'], ammo_refills.STICK_BAG_ACTOR)
            self.assertIs(rows[rid]['IsAbleToGetBagIfGet'], True)
        for rid in ('TBox_DekuNutBundle', 'Obj_DekuNut_GS', 'Shop_RandoOnce_cafebabe', 'Obj_DekuNut'):
            self.assertEqual(rows[rid]['SmallBagActor'], ammo_refills.NUT_BAG_ACTOR)
            self.assertIs(rows[rid]['IsAbleToGetBagIfGet'], True)
        self.assertEqual(ammo_refills.patch_table(patched), patched)


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class AmmoRefillNupTests(unittest.TestCase):
    def test_native_packs_and_pouch_table_are_exhaustive(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members

        nup = Nup(NUP)
        try:
            d, m = dictionaries(nup), effective_members(nup)
            read = lambda p: decompress(nup.read(m[p]), d)

            found = set()
            for path in sorted(m):
                if not path.startswith('Pack/Actor/') or not path.endswith('.pack.zs'):
                    continue
                files = sarc(read(path))
                for inner, raw in files.items():
                    if 'PouchContentParam/' not in inner:
                        continue
                    if byml_codec.load(raw)['root'].get('SmallBagActor', '') in ammo_refills.BAG_ACTORS:
                        found.add(path)
            self.assertEqual(
                found,
                set(ammo_refills.NATIVE_PACKS) - set(ammo_refills.BUNDLE_BAG_NATIVE_PACKS),
            )

            existing, generated = {}, {}
            records = ammo_refills.apply(existing, generated, read)
            self.assertTrue(set(ammo_refills.NATIVE_PACKS) <= set(records))
            self.assertIn(ammo_refills.GLOBAL_AI_PACK, records)
            self.assertIn(ammo_refills.TABLE, records)
            for path in ammo_refills.NATIVE_PACKS:
                self.assertEqual(ammo_refills.patch_pack(existing[path])[1], [])
            self.assertEqual(ammo_refills.patch_global_ai_pack(existing[ammo_refills.GLOBAL_AI_PACK])[1], [])
            for path in ammo_refills.BUNDLE_BAG_NATIVE_PACKS:
                files = sarc(existing[path])
                for inner, want_bag in ammo_refills.BUNDLE_BAG_POUCH_PATHS.items():
                    if inner in files:
                        root = byml_codec.load(files[inner])['root']
                        self.assertEqual(root.get('SmallBagActor'), want_bag)
                        self.assertIs(root.get('IsAbleToGetBagIfGet'), True)
            self.assertEqual(ammo_refills.patch_table(existing[ammo_refills.TABLE]), existing[ammo_refills.TABLE])

            # Simulate EventTriggerGetFirstExpansionMaxNumActor in patched PouchContent.event.root.ainb
            # across all Stick/Nut actors and all 3 bag tiers (never downgrading Medium/Large bags).
            import ainb
            ai_files = sarc(existing[ammo_refills.GLOBAL_AI_PACK])
            doc = ainb.AINB.from_binary(ai_files[ammo_refills.POUCH_EVENT_AINB]).as_dict()
            nodes = {n['Node Index']: n for n in doc['Nodes']}
            entry = next(n for n in nodes.values() if n.get('Name') == 'EventTriggerGetFirstExpansionMaxNumActor')

            def run_expansion(actor_name, owned_flags):
                granted = []

                def step(idx):
                    node = nodes[idx]
                    ntype = node.get('Node Type')
                    if ntype == 'Element_StringSelector':
                        plugs = node['Plugs']['Child']
                        match = next((p for p in plugs if p.get('Condition') == actor_name), None)
                        if match is None:
                            match = next(p for p in plugs if p.get('Is Default') is True)
                        step(match['Node Index'])
                    elif ntype == 'Element_BoolSelector':
                        q = nodes[node['Queries'][0]]
                        flag_name = q['Parameters']['Inputs']['String'][0]['Default Value']
                        branch = 'True' if flag_name in owned_flags else 'False'
                        nxt = next(p['Node Index'] for p in node['Plugs']['Child'] if p['Name'] == branch)
                        step(nxt)
                    elif node.get('Name') == 'OneShotAddOrRemovePouchContent':
                        granted.append(
                            next(p['Default Value'] for p in node['Parameters']['Inputs']['String'] if p['Name'] == 'Actor')
                        )
                    elif node.get('Name') == 'OneshotDoNothing':
                        return
                    else:
                        self.fail(f'Unexpected expansion node: {node}')

                step(entry['Plugs']['Child'][0]['Node Index'])
                return granted

            for stick_actor in ammo_refills.STICK_EXPANSION_ACTORS:
                self.assertEqual(run_expansion(stick_actor, set()), [ammo_refills.STICK_BAG_ACTOR], stick_actor)
                for owned in ('IsGet.Item_StickBag_Small', 'IsGet.Item_StickBag_Medium', 'IsGet.Item_StickBag_Large'):
                    self.assertEqual(run_expansion(stick_actor, {owned}), [], (stick_actor, owned))
            for nut_actor in ammo_refills.NUT_EXPANSION_ACTORS:
                self.assertEqual(run_expansion(nut_actor, set()), [ammo_refills.NUT_BAG_ACTOR], nut_actor)
                for owned in ('IsGet.Item_NutBag_Small', 'IsGet.Item_NutBag_Medium', 'IsGet.Item_NutBag_Large'):
                    self.assertEqual(run_expansion(nut_actor, {owned}), [], (nut_actor, owned))
            self.assertEqual(run_expansion('Obj_Rupee_Green', set()), [])
        finally:
            nup.stream.close()


if __name__ == '__main__':
    unittest.main()
