import _src_path  # noqa: F401
import unittest

from oot_rando.formats import byml_codec
from oot_rando.formats.byml_writer import lift_actors, patch_strings
from oot_rando.formats.inspect_resources import Byml
import os

from oot_rando.game.item_forms import (DROP_BODY_SHAPE, DROP_CLEARANCE, DROP_CONTROLLER_SET,
                                       DROP_PHYSICS_PARAM, DROP_PREFIX, DROP_TGT_SHAPE,
                                       GROUND_LIFT, LIFT_MARGIN, MAX_WORLD_SCALE, MIN_WORLD_LIFT,
                                       MODEL_BOTTOM, RAW_BFRES_BOTTOM, SHELF_MARGIN, SHOP_PREFIX,
                                       SMALL_MODELS, WORLD_SIZE, build_pack, ground_lift, lifted,
                                       model_bottom, pack_path, world_scale)


def _map():
    actors = [{'Gyaml': 'Obj_Heart_Piece', 'Hash': 1, 'Translate': [1.0, 2.5, 3.0]},
              {'Gyaml': 'Obj_Rupee_Red', 'Hash': 2, 'Translate': [4.0, 5.0, 6.0]}]
    return byml_codec.dump({'endian': '<', 'version': 7, 'root': {'Actors': actors}})


class GroundLiftTests(unittest.TestCase):
    def test_token_on_a_ground_spot_is_lifted(self):
        self.assertGreater(ground_lift('Obj_Heart_Piece', 'Obj_Token_Gold'), 0)
        self.assertEqual(ground_lift('Obj_Token_Gold', 'Obj_Token_Gold'), 0)
        self.assertEqual(ground_lift('Obj_Rupee_Red', 'Obj_Heart_Piece'), 0)

    def test_lift_after_string_edit_moves_only_that_actor(self):
        height = GROUND_LIFT['Obj_Token_Gold']
        raw = patch_strings(_map(), [{'path': ('Actors', 0, 'Gyaml'), 'before': 'Obj_Heart_Piece',
                                      'after': 'Obj_Token_Gold'}])
        actors = Byml(lift_actors(raw, {0: height})).root['Actors']
        self.assertEqual(actors[0]['Gyaml'], 'Obj_Token_Gold')
        self.assertEqual(actors[0]['Translate'], [1.0, lifted(2.5, height), 3.0])
        self.assertEqual(actors[1]['Translate'], [4.0, 5.0, 6.0])

    def test_no_height_keeps_bytes(self):
        raw = _map()
        self.assertIs(lift_actors(raw, {}), raw)
        self.assertIs(lift_actors(raw, {0: 0.0}), raw)


class WorldScaleTests(unittest.TestCase):
    def test_small_key_items_are_scaled_up_to_the_token_size(self):
        self.assertEqual(world_scale('Obj_Rando_Item_Gauntlet_Goron'), MAX_WORLD_SCALE)
        self.assertAlmostEqual(world_scale('Obj_Rando_Item_Range_SlingShot'), 1.16)
        # Progressive tokens are drawn with their family's first level.
        self.assertEqual(world_scale('Obj_Rando_Item_Prog_Strength_1'), MAX_WORLD_SCALE)
        self.assertAlmostEqual(world_scale('Obj_Rando_Item_Prog_Slingshot_2'), 1.16)
        self.assertEqual(world_scale('Obj_Rando_Item_Prog_Hookshot_1'), 1.0)
        for actor in ('Obj_Rando_Item_Hookshot', 'Obj_Token_Gold', 'Obj_Heart_Piece',
                      'Item_Gauntlet_Goron', 'Obj_RandoDrop_Item_Gauntlet_Goron'):
            self.assertEqual(world_scale(actor), 1.0, actor)

    def test_derived_pickup_lifted_by_its_model_bottom(self):
        # Freestanding Obj_Rando_* is lifted to at least MIN_WORLD_LIFT (0.25m, PR #147).
        self.assertAlmostEqual(ground_lift('Obj_Heart_Piece', 'Obj_Rando_Item_Hookshot'), MIN_WORLD_LIFT)
        self.assertAlmostEqual(ground_lift('Obj_Rupee_Red', 'Obj_Rando_Item_Arrow_Light'), 0.377 + LIFT_MARGIN)
        self.assertAlmostEqual(ground_lift('Obj_Heart_Piece', 'Obj_Rando_Item_Prog_Hookshot_1'), MIN_WORLD_LIFT)
        self.assertAlmostEqual(ground_lift('Obj_Heart_Piece', 'Obj_Rando_Item_AP_Medal'), MIN_WORLD_LIFT)
        # Item_Stone_Forest uses RAW_BFRES_BOTTOM (-0.156) * world_scale (1.34) + 0.05 = 0.259 > MIN_WORLD_LIFT.
        stone_scale = world_scale('Obj_Rando_Item_Stone_Forest')
        self.assertAlmostEqual(
            ground_lift('Obj_Heart_Piece', 'Obj_Rando_Item_Stone_Forest'),
            round(0.156 * stone_scale + LIFT_MARGIN, 3),
        )
        self.assertEqual(ground_lift('Obj_Rando_Item_Hookshot', 'Obj_Rando_Item_Hookshot'), 0.0)
        self.assertEqual(ground_lift('Obj_Heart_Piece', 'Obj_RandoDrop_Item_Hookshot'), 0.0)

    def test_shop_shelf_lift_and_unlifted_sold_out_board(self):
        self.assertAlmostEqual(ground_lift('Shop_ArrowBundle_01', SHOP_PREFIX + 'Item_Token_Gold'),
                               round(0.193 + SHELF_MARGIN, 3))
        self.assertAlmostEqual(ground_lift('Shop_ArrowBundle_01', SHOP_PREFIX + 'Item_Stone_Forest'),
                               round(0.156 + SHELF_MARGIN, 3))
        self.assertAlmostEqual(ground_lift('Shop_ArrowBundle_01', SHOP_PREFIX + 'Item_Medal_Forest'),
                               round(0.183 + SHELF_MARGIN, 3))
        self.assertAlmostEqual(ground_lift('Shop_ArrowBundle_01', SHOP_PREFIX + 'Item_Hookshot'),
                               round(0.152 + SHELF_MARGIN, 3))
        self.assertEqual(ground_lift('Shop_ArrowBundle_01', SHOP_PREFIX + 'Obj_Heart_Piece'), 0.0)

        from oot_rando.patching.repeatable_adapter import SOLD_OUT_BOARD, patch_repeatable_sources
        orig_y = 111.18
        lifted_y = lifted(orig_y, ground_lift('Shop_ArrowBundle_01', SHOP_PREFIX + 'Item_Medal_Forest'))
        base_doc = {'endian': '<', 'version': 7, 'root': {'Actors': [
            {'Gyaml': 'Shop_ArrowBundle_01', 'Hash': byml_codec.U64(100),
             'Translate': [1.0, orig_y, 2.0], 'Rotate': [0.0, 0.0, 0.0]},
        ]}}
        lifted_doc = {'endian': '<', 'version': 7, 'root': {'Actors': [
            {'Gyaml': 'Shop_RandoOnce_0123456789abcdef', 'Hash': byml_codec.U64(100),
             'Translate': [1.0, lifted_y, 2.0], 'Rotate': [0.0, 0.0, 0.0]},
        ]}}
        maps = {'Banc/Shop.bcett.byml.zs': {'root': base_doc['root'], 'raw': byml_codec.dump(base_doc)}}
        raw_maps = {'Banc/Shop.bcett.byml.zs': byml_codec.dump(lifted_doc)}
        records = [{'shelves': [{'resource': 'Banc/Shop.bcett.byml.zs', 'index': 0, 'board_hash': 200}]}]
        patch_repeatable_sources(records, maps, raw_maps)
        actors = Byml(raw_maps['Banc/Shop.bcett.byml.zs']).root['Actors']
        self.assertEqual(len(actors), 2)
        self.assertAlmostEqual(actors[0]['Translate'][1], lifted_y, places=4)
        self.assertEqual(actors[1]['Gyaml'], SOLD_OUT_BOARD)
        self.assertAlmostEqual(actors[1]['Translate'][1], orig_y, places=4)

    def test_scaled_model_lifted_by_its_scaled_bottom(self):
        scale = world_scale('Obj_Rando_Item_Range_SlingShot')
        self.assertAlmostEqual(ground_lift('Obj_Heart_Piece', 'Obj_Rando_Item_Range_SlingShot'),
                               max(MIN_WORLD_LIFT, round(0.09 * scale + LIFT_MARGIN, 3)), places=3)
        # Item_Arrow_Light is unscaled (1.0) and taller than MIN_WORLD_LIFT.
        self.assertAlmostEqual(ground_lift('Obj_Heart_Piece', 'Obj_Rando_Item_Arrow_Light'),
                               round(0.377 + LIFT_MARGIN, 3), places=3)

    def test_model_bottom_combines_actor_info_and_raw_bfres_overrides(self):
        fake_info = {
            'Item_Stone_Forest': {'ModelAabbMin': {'X': -0.1, 'Y': 0.0014, 'Z': -0.1}},
            'Item_Soul_Stalfos': {'ModelAabbMin': {'X': -0.1, 'Y': 0.01, 'Z': -0.1}},
            'Item_Custom_Deep': {'ModelAabbMin': {'X': -0.1, 'Y': -0.42, 'Z': -0.1}},
        }
        self.assertAlmostEqual(model_bottom('Item_Stone_Forest', fake_info), RAW_BFRES_BOTTOM['Item_Stone_Forest'])
        self.assertAlmostEqual(model_bottom('Item_Token_Gold', fake_info), RAW_BFRES_BOTTOM['Item_Token_Gold'])
        self.assertAlmostEqual(model_bottom('Item_Soul_Stalfos', fake_info), 0.01)
        self.assertAlmostEqual(model_bottom('Item_Custom_Deep', fake_info), -0.42)

    def test_scale_added_as_a_new_float_array(self):
        raw = patch_strings(_map(), [
            {'path': ('Actors', 0, 'Gyaml'), 'before': 'Obj_Heart_Piece', 'after': 'Obj_Rando_Item_AgonyStone'},
            {'path': ('Actors', 0, 'Scale'), 'before': None, 'after': (3.0, 3.0, 3.0)}])
        actors = Byml(lift_actors(raw, {0: 0.1})).root['Actors']
        self.assertEqual(actors[0]['Scale'], [3.0, 3.0, 3.0])
        self.assertEqual(actors[0]['Translate'], [1.0, lifted(2.5, 0.1), 3.0])
        self.assertNotIn('Scale', actors[1])
        self.assertEqual(actors[1]['Gyaml'], 'Obj_Rupee_Red')

    def test_float_array_only_as_a_new_leaf(self):
        for change in ({'path': ('Actors', 0, 'Scale'), 'before': 'x', 'after': (1.0,)},
                       {'path': ('Actors', 0, 'Scale'), 'before': None, 'after': ()},
                       {'path': ('Actors', 0, 'Scale'), 'before': None, 'after': ('a',)}):
            with self.assertRaises(ValueError):
                patch_strings(_map(), [change])

    @unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
    def test_small_models_match_the_game(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        nup = Nup(os.environ['OOT_NUP'])
        raw = decompress(nup.read(nup.latest('romfs/RSDB/ActorInfo.Product.111.rstbl.byml.zs')), dictionaries(nup))
        rows = {row['__RowId']: row for row in byml_codec.load(raw)['root']}
        for actor, extent in SMALL_MODELS.items():
            low, high = rows[actor]['ModelAabbMin'], rows[actor]['ModelAabbMax']
            self.assertAlmostEqual(max(high[k] - low[k] for k in 'XYZ'), extent, delta=0.002, msg=actor)
            self.assertLess(extent, WORLD_SIZE)
        # Rando-built actors take their ActorInfo model box from a native weapon.
        from oot_rando.patching.master_sword_item import MASTER_SWORD_ACTOR, WEAPON
        derived = {MASTER_SWORD_ACTOR: WEAPON}
        for actor, bottom in MODEL_BOTTOM.items():
            row = rows[derived.get(actor, actor)]
            self.assertAlmostEqual(row['ModelAabbMin']['Y'], bottom, delta=0.002, msg=actor)
        for actor, row in rows.items():
            low = (row.get('ModelAabbMin') or {}).get('Y', 0.0)
            if actor.startswith(('Item_', 'TBox_')) and -1 < low < -0.02 and not actor.endswith(
                    ('_ImportantMenu', '_Holder')) and actor not in ('Item_Token_Gold', 'Item_OrnamentalBottle_Milk',
                                                                    'Item_Hat_FishingPondOwner'):
                self.assertIn(actor, MODEL_BOTTOM)

    @unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
    def test_drop_item_phive_shapes_prevent_floor_clipping(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.game.world_maps import effective_members
        nup = Nup(os.environ['OOT_NUP'])
        try:
            members = effective_members(nup)
            dicts = dictionaries(nup)
            actor_info = {
                row['__RowId']: row
                for row in byml_codec.load(
                    decompress(nup.read(members['RSDB/ActorInfo.Product.111.rstbl.byml.zs']), dicts)
                )['root']
            }
            def read_pack(actor):
                path = f'Pack/Actor/{actor}.pack.zs'
                return sarc(decompress(nup.read(members[path]), dicts)) if path in members else None

            cases = (
                ('Item_Stone_Forest', 0.156 + DROP_CLEARANCE, True),     # 0.206 > 0.20 -> Capsule
                ('Item_Medal_Forest', 0.183 + DROP_CLEARANCE, True),     # 0.233 > 0.20 -> Capsule
                ('Item_Arrow_Light', 0.377 + DROP_CLEARANCE, True),      # 0.427 > 0.20 -> Capsule
                ('Item_Bottle', 0.088 + DROP_CLEARANCE, False),          # 0.138 <= 0.20 -> shifted Sphere
                ('Obj_Heart_Piece', DROP_CLEARANCE, False),              # 0.050 <= 0.20 -> shifted Sphere
            )
            for canonical, expected_lift, expect_capsule in cases:
                with self.subTest(canonical=canonical):
                    raw_pack, _ = build_pack(
                        DROP_PREFIX + canonical, read_pack, byml_codec, actor_info_by_id=actor_info
                    )
                    files = sarc(raw_pack)
                    # Unique PhysicsParam -> ControllerSetParam -> ShapeParam paths (no vanilla cache collision!).
                    self.assertNotIn(DROP_BODY_SHAPE, files)
                    self.assertNotIn(DROP_TGT_SHAPE, files)
                    self.assertNotIn(DROP_CONTROLLER_SET, files)
                    self.assertNotIn(DROP_PHYSICS_PARAM, files)
                    actor_doc = byml_codec.load(
                        files[f'Actor/{DROP_PREFIX}{canonical}.engine__actor__ActorParam.bgyml']
                    )['root']
                    phys_path = pack_path(actor_doc['Components']['PhysicsRef'])
                    self.assertIn('RandoDrop_Lift', phys_path)
                    ctrl_path = pack_path(byml_codec.load(files[phys_path])['root']['ControllerSetPath'])
                    self.assertIn('RandoDrop_Lift', ctrl_path)
                    shapes = {
                        e['Name']: pack_path(e['FilePath'])
                        for e in byml_codec.load(files[ctrl_path])['root']['ShapeNamePathAry']
                    }
                    self.assertIn('RandoDrop_Lift', shapes['Body_Body'])
                    self.assertIn('RandoDrop_Lift', shapes['Tgt_TgtBody'])
                    body = byml_codec.load(files[shapes['Body_Body']])['root']
                    tgt = byml_codec.load(files[shapes['Tgt_TgtBody']])['root']
                    self.assertAlmostEqual(body['AutoCalc']['Min']['Y'], -expected_lift, places=3)
                    self.assertAlmostEqual(tgt['AutoCalc']['Min']['Y'], -expected_lift, places=3)
                    self.assertAlmostEqual(tgt['Cylinder'][0]['CenterA']['Y'], -expected_lift, places=3)
                    if expect_capsule:
                        self.assertEqual(body['Sphere'], [])
                        self.assertEqual(len(body['Capsule']), 1)
                        self.assertAlmostEqual(body['Capsule'][0]['CenterA']['Y'], 0.20 - expected_lift, places=3)
                        self.assertAlmostEqual(body['Capsule'][0]['CenterB']['Y'], 0.20, places=3)
                    else:
                        self.assertNotIn('Capsule', body)
                        self.assertEqual(len(body['Sphere']), 1)
                        self.assertAlmostEqual(body['Sphere'][0]['Center']['Y'], 0.20 - expected_lift, places=3)
        finally:
            nup.stream.close()


if __name__ == '__main__':
    unittest.main()
