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
            'HavePlayedEvent.Dm_Kokiri_0000',
            'HavePlayedEvent.Dm_HrlCastle_0005',
            'IsVisitLocation.Market',
            'HavePlayedEvent.Dm_Kakariko_0000',
            'IsVisitLocation.KakarikoVillage',
            'KokiriForest_Kokiri_011_NaviAttentionFirstZL',
            'KokiriForest_Kokiri_011_StopInFrontOfShop_00',
            'KokiriForest_Tutorial_BasicGuide',
        ):
            self.assertTrue(auto_skip_cutscenes.START_VALUES.get(flag), flag)

    def test_shops_require_shopkeepers_soul_and_tribal_language(self):
        dummy_shopkeeper = [{
            'resource': 'Banc/Market/Market_Child_Static.bcett.byml.zs',
            'index': 0,
            'folder': 'Market',
            'actor': 'Npc_Hylia_021_Shop_Child',
            'hash': '12345',
            'presence': None,
        }]
        soul_plan = npc_soul_adapter.plan_npc_souls('all', dummy_shopkeeper)
        lang_plan = npc_soul_adapter.plan_languages('all')
        for loc, tribe in (
            ('KF Shop Item 1', 'Kokiri'),
            ('Market Bazaar Item 4', 'Hylian'),
            ('Market Bombchu Shop Item 2', 'Hylian'),
            ('GC Shop Item 6', 'Goron'),
            ('ZD Shop Item 7', 'Zora'),
        ):
            self.assertIn('Soul (NPC:Shopkeepers)', soul_plan['location_requirements'].get(loc, ()), loc)
            self.assertIn(f'Soul (Lang:{tribe})', lang_plan['location_requirements'].get(loc, ()), loc)

    def test_intro_saria_gated_when_skip_intro_saria_enabled(self):
        intro_saria = [{
            'resource': npc_soul_adapter.INTRO_SARIA_MAP,
            'index': 0,
            'folder': 'KokiriForest',
            'actor': 'Npc_Kokiri_Saria_Child',
            'hash': npc_soul_adapter.INTRO_SARIA_HASH,
            'presence': None,
        }]
        kept = npc_soul_adapter.plan_npc_souls('all', intro_saria, skip_intro_saria=False)
        gated = npc_soul_adapter.plan_npc_souls('all', intro_saria, skip_intro_saria=True)
        self.assertEqual(kept['edits'], [])
        self.assertEqual(len(gated['edits']), 1)

    def test_iron_knuckle_soul_and_weapon_bags_constants(self):
        self.assertIn('IronKnuckle', soul_models.MESH_DONORS)
        self.assertEqual([w[0] for w in progressive.WEAPON_BAGS], ['Slingshot', 'Bow'])

    def test_shop_shelves_gated_by_shopkeepers_and_mask_salesman_souls(self):
        self.assertEqual(npc_soul_adapter.npc_family_of('Shop_Bombchu_001'), 'Shopkeepers')
        self.assertEqual(npc_soul_adapter.npc_family_of('Shop_Mask_Keaton'), 'MaskSalesman')
        self.assertIsNone(npc_soul_adapter.npc_family_of('Shop_Board_SoldOut'))

        fake_maps = {
            'Banc/Market/Market_Child_Static.bcett.byml.zs': {
                'root': {
                    'Actors': [
                        {'Gyaml': 'Shop_Bombchu_001', 'Hash': 101},
                        {'Gyaml': 'Shop_Mask_Keaton', 'Hash': 102},
                        {'Gyaml': 'Shop_Board_SoldOut', 'Hash': 103},
                    ],
                },
            },
        }
        scanned = npc_soul_adapter.scan_npcs(fake_maps)
        self.assertEqual({n['actor'] for n in scanned}, {'Shop_Bombchu_001', 'Shop_Mask_Keaton'})
        plan = npc_soul_adapter.plan_npc_souls('all', scanned)
        by_actor = {e['actor']: e for e in plan['edits']}
        self.assertEqual(by_actor['Shop_Bombchu_001']['soul'], 'NPC:Shopkeepers')
        self.assertEqual(by_actor['Shop_Mask_Keaton']['soul'], 'NPC:MaskSalesman')

    def test_gold_rupees_gated_to_adult_logic(self):
        import hashlib
        from oot_rando.catalog.filler_drops import roll_synthetic_filler_item
        from oot_rando.randomizer.full_randomizer import DetRandom

        rng = DetRandom(hashlib.sha256(b'gold-adult-gate-main').digest())
        for age in ('child', None):
            items = [roll_synthetic_filler_item(rng, ice_traps_enabled=False, age=age, form='world') for _ in range(10_000)]
            self.assertNotIn('Rupees (200)', items, f'age={age} unexpectedly rolled Gold Rupee')
        adult_items = [roll_synthetic_filler_item(rng, ice_traps_enabled=False, age='adult', form='world') for _ in range(10_000)]
        self.assertIn('Rupees (200)', adult_items)

    def test_auto_skip_includes_kokiri_011_have_played_event_flags(self):
        vals = auto_skip_cutscenes.start_values()
        for flag in (
            'HavePlayedEvent.KokiriForest_Kokiri_011_StopInFrontOfShop_00',
            'HavePlayedEvent.SubEvent_Kokiri_011_FocusOnNPC',
            'KokiriForest_Npc_Kokiri_011_Child_LockOnAttentionFlag',
            'Area_InterestDisplay_01',
        ):
            self.assertIs(vals.get(flag), True, flag)


if __name__ == '__main__':
    unittest.main()
