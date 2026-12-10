"""Regression tests for playtest batch fixes on main."""
import _src_path  # noqa: F401
import inspect
import unittest

from oot_rando.game.check_names import FREESTANDING_KINDS
from oot_rando.game.extra_sources import KNOWN_SOURCE_LOCATIONS, ROOM_REGIONS
from oot_rando.game.item_forms import MODEL_KEYS, WORLD_CANONICAL
from oot_rando.logic.world import World
from oot_rando.patching import auto_skip_cutscenes, npc_soul_adapter, progressive, soul_adapter, soul_models


class MainPlaytestBatchRegressionTests(unittest.TestCase):
    def test_llr_gs_back_wall_requires_ranged_at_night(self):
        world = World()
        rule = world.remake['location_rules']['LLR GS Back Wall']
        self.assertIn('Boomerang', rule)
        self.assertIn('Hookshot', rule)
        self.assertIn('at_night', rule)
        self.assertEqual(KNOWN_SOURCE_LOCATIONS['HyruleField#gs#2730878115209290675'], 'LLR GS Back Wall')

    def test_kf_underwater_rupee_is_child_without_scale(self):
        world = World()
        rule = world.remake['events']['Kokiri Forest']['KF Underwater Rupee Reach']
        self.assertEqual(rule, 'is_child')

    def test_gv_waterfall_poh_registered(self):
        self.assertEqual(WORLD_CANONICAL['Obj_GerudoValley_Heart_Piece'], 'Obj_Heart_Piece')
        self.assertEqual(FREESTANDING_KINDS['Obj_GerudoValley_Heart_Piece'], 'heart_piece')
        self.assertEqual(KNOWN_SOURCE_LOCATIONS['GerudoValley#free#16129198288828948135'],
                         'GV Waterfall Freestanding PoH')

    def test_market_guard_house_includes_crates(self):
        guard = [r for r in ROOM_REGIONS if r[3] == 'Market Guard House']
        self.assertEqual(len(guard), 1)
        self.assertIn('pots', guard[0][1])
        self.assertIn('crates', guard[0][1])

    def test_npc_souls_bombchu_mido_and_llr_horses_not_cows(self):
        self.assertNotIn('Npc_Hylia_021_Shop_Child', npc_soul_adapter.NPC_EXCLUDED_PREFIXES)
        self.assertNotIn('Npc_Kokiri_Mido', npc_soul_adapter.NPC_EXCLUDED_PREFIXES)
        self.assertIn('Npc_Kokiri_Mido', npc_soul_adapter.NPC_SOUL_EXCLUDED_PREFIXES)
        self.assertFalse(npc_soul_adapter.npc_excluded('Npc_Hylia_021_Shop_Child', 'Market'))
        self.assertEqual(npc_soul_adapter.npc_family_of('Npc_Hylia_021_Shop_Child'), 'Shopkeepers')
        self.assertEqual(npc_soul_adapter.LLR_HORSE_FAMILIES['Animal_Horse'], 'Malon')
        self.assertEqual(npc_soul_adapter.LLR_HORSE_FAMILIES['Animal_Horse_Archery'], 'Malon')
        self.assertEqual(npc_soul_adapter.LLR_HORSE_FAMILIES['Animal_Horse_For_Ingo'], 'Ingo')
        self.assertNotIn('Animal_Cow', npc_soul_adapter.LLR_HORSE_FAMILIES)
        self.assertNotIn('Animal_Epona_Child', npc_soul_adapter.LLR_HORSE_FAMILIES)
        self.assertNotIn('Animal_Epona_Adult', npc_soul_adapter.LLR_HORSE_FAMILIES)

    def test_auto_skip_flags_and_fmab_key(self):
        self.assertIn('ModelVariationFmabFrame', MODEL_KEYS)
        self.assertIn('ModelVariationFmabFrame', inspect.getsource(soul_adapter.build_item_files))
        for flag in (
            'HavePlayedEvent.Dm_LonLon_0010',
            'IsVisitLocation.LonLonRanch',
            'HavePlayedEvent.Dm_LakeHrl_0000',
            'IsVisitLocation.LakeHylia',
            'HavePlayedEvent.Dm_Deku_0000',
            'IsVisitLocation.InsideTheDekuTree',
            'KokiriForest_Kokiri_011_NaviAttentionFirstZL',
            'KokiriForest_Tutorial_BasicGuide',
        ):
            self.assertTrue(auto_skip_cutscenes.START_VALUES.get(flag), flag)

    def test_iron_knuckle_soul_and_weapon_bags_constants(self):
        self.assertIn('IronKnuckle', soul_models.MESH_DONORS)
        self.assertEqual([w[0] for w in progressive.WEAPON_BAGS], ['Slingshot', 'Bow'])


if __name__ == '__main__':
    unittest.main()
