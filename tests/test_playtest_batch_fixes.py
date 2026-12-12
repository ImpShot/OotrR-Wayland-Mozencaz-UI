"""Regression tests for playtest batch fixes on main."""
import _src_path  # noqa: F401
import inspect
from pathlib import Path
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

    def test_breakable_drops_enables_lethal_drop_reasons_without_lifting_drops(self):
        import os
        from oot_rando.formats import byml_codec
        from oot_rando.patching import breakable_drops

        synthetic_default = {
            'endian': '<',
            'version': 7,
            'root': {
                'CellList': {
                    'AI___Data': {'$type': breakable_drops.CELL_TYPE, 'IsIgnoreThisDeathReason': True},
                    'AutoPlacementMgr___Data': {'$type': breakable_drops.CELL_TYPE, 'IsIgnoreThisDeathReason': True},
                    'Burned___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 321054246, 'IsDropItem': True},
                    'Eaten___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 3265626599},
                    'Exploded___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 321054246, 'IsDropItem': True},
                    'FallIntoAbyss___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 3265626599},
                    'Frozen___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 321054246, 'IsDropItem': True},
                    'LifeCondition___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 3265626599},
                    'LifeDepleted___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 321054246, 'IsDropItem': True},
                    'PhysicsKinematicCollision___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 321054246},
                    'PickedUp___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 321054246},
                    'SideCrushed___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 3265626599},
                    'Unequiped___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 321054246},
                    'UpperCrushed___Data': {'$type': breakable_drops.CELL_TYPE, 'DeathProcedure': 3265626599},
                },
                'TableType': breakable_drops.TABLE_TYPE,
            },
        }
        synthetic_scrub = {
            'endian': '<',
            'version': 7,
            'root': {
                '$parent': breakable_drops.DEFAULT_WORK,
                'CellList': {
                    'AI___Data': {
                        '$type': breakable_drops.CELL_TYPE,
                        'IsIgnoreThisDeathReason': False,
                        'IsRegisteredEnemyDictionary': False,
                    },
                },
            },
        }
        patched_scrub_raw = breakable_drops.patch_death_procedures(
            byml_codec.dump(synthetic_scrub),
            synthetic_default['root'],
        )
        self.assertEqual(
            breakable_drops.patch_death_procedures(patched_scrub_raw, synthetic_default['root']),
            patched_scrub_raw,
        )
        merged_pot = breakable_drops.merge_cells(
            synthetic_default['root'],
            byml_codec.load(patched_scrub_raw)['root'],
        )
        for lethal in (
            'LifeDepleted___Data',
            'Exploded___Data',
            'Burned___Data',
            'Frozen___Data',
            'AI___Data',
            'PhysicsKinematicCollision___Data',
            'SideCrushed___Data',
            'UpperCrushed___Data',
            'FallIntoAbyss___Data',
            'Eaten___Data',
        ):
            self.assertIs(merged_pot[lethal].get('IsDropItem'), True, lethal)
        for non_drop in ('PickedUp___Data', 'Unequiped___Data', 'AutoPlacementMgr___Data', 'LifeCondition___Data'):
            self.assertNotEqual(merged_pot[non_drop].get('IsDropItem'), True, non_drop)

        nup_env = os.environ.get('OOT_NUP')
        if not nup_env or not Path(nup_env).is_file():
            return

        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.game.item_forms import resolve_components
        from oot_rando.game.world_maps import effective_members

        nup = Nup(Path(nup_env))
        try:
            dic = dictionaries(nup)
            members = effective_members(nup)

            existing = {}
            plain_raw = {}
            crate_pack_raw = decompress(nup.read(members['Pack/Actor/Obj_BrokenBox_A_01.pack.zs']), dic)
            crate_files = dict(sarc(crate_pack_raw))
            crate_files['Actor/Obj_RandoSource_testcrate0000001.engine__actor__ActorParam.bgyml'] = byml_codec.dump({
                'endian': '<',
                'version': 7,
                'root': {
                    '$parent': 'Work/Actor/Obj_BrokenBox_A_01.engine__actor__ActorParam.gyml',
                    'Components': {},
                },
            })
            generated = {
                'Pack/Actor/Obj_RandoSource_testcrate0000001.pack.zs': (
                    byml_codec.build_sarc(crate_files),
                    'Pack/Actor/Obj_BrokenBox_A_01.pack.zs',
                ),
            }

            rep = breakable_drops.apply(
                existing,
                plain_raw,
                generated,
                lambda p: nup.read(members[p]),
                lambda p: decompress(nup.read(members[p]), dic),
            )
            self.assertIn(breakable_drops.SCRUB_BUSINESS_DEATH_PROC_PATH, plain_raw)
            self.assertIn(breakable_drops.RANDO_DEFAULT_DEATH_PROC_PATH, generated)
            self.assertIn(breakable_drops.RANDO_ALWAYS_RESPAWN_DEATH_PROC_PATH, generated)
            self.assertIn('Pack/Actor/Obj_RandoSource_testcrate0000001.pack.zs', rep['repointed_packs'])

            default_root = byml_codec.load(nup.read(members[breakable_drops.DEFAULT_DEATH_PROC_PATH]))['root']
            scrub_root = byml_codec.load(plain_raw[breakable_drops.SCRUB_BUSINESS_DEATH_PROC_PATH])['root']
            pot_cells = breakable_drops.merge_cells(default_root, scrub_root)
            self.assertIs(pot_cells['PhysicsKinematicCollision___Data'].get('IsDropItem'), True)
            self.assertIs(pot_cells['AI___Data'].get('IsDropItem'), True)
            self.assertIs(pot_cells['SideCrushed___Data'].get('IsDropItem'), True)
            self.assertNotEqual(pot_cells['PickedUp___Data'].get('IsDropItem'), True)

            patched_crate_sarc = generated['Pack/Actor/Obj_RandoSource_testcrate0000001.pack.zs'][0]
            self.assertIsNone(
                breakable_drops.patch_pack(patched_crate_sarc, pack_actor='Obj_RandoSource_testcrate0000001')[1]
            )
            patched_crate_files = sarc(patched_crate_sarc)
            comps = resolve_components(patched_crate_files, 'Obj_RandoSource_testcrate0000001', byml_codec)
            dp_doc = byml_codec.load(patched_crate_files[comps['DeathRef'][1:]])['root']
            self.assertEqual(dp_doc['DeathProcedures'], breakable_drops.RANDO_DEFAULT_WORK)
        finally:
            nup.stream.close()

    def test_rsdb_tag_skip_drop_preload_and_rank_table_prevents_dropmgr_64_slot_exhaustion(self):
        import os
        from oot_rando.formats import byml_codec
        from oot_rando.patching import rsdb_tag

        synth_doc = {
            'endian': '<',
            'version': 7,
            'root': {
                'BitTable': bytearray(b'\x05\x00\x00\x00'),
                'PathList': [
                    'Work/Actor/', 'Actor_A', '.engine__actor__ActorParam.gyml',
                    'Work/Actor/', 'Actor_B', '.engine__actor__ActorParam.gyml',
                ],
                'RankTable': b'\x01\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00',
                'TagList': ['Pot', 'Rupee', 'skipDropPreLoad'],
            },
        }
        roundtripped = byml_codec.load(byml_codec.dump(synth_doc))
        self.assertEqual(roundtripped['root']['BitTable'], b'\x05\x00\x00\x00')
        self.assertEqual(
            rsdb_tag.build_rank_table(b'\x05', 2, 3),
            b'\x01\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00',
        )

        nup_env = os.environ.get('OOT_NUP')
        if not nup_env or not Path(nup_env).is_file():
            return

        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import Byml, decompress, dictionaries, sarc
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.soul_adapter import RSDB_FILES

        nup = Nup(Path(nup_env))
        try:
            dic = dictionaries(nup)
            members = effective_members(nup)

            vanilla_tag_raw = decompress(nup.read(members[rsdb_tag.RSDB_TAG]), dic)
            doc, tag_list, entries, keep_triples = rsdb_tag.decode_tag_table(vanilla_tag_raw)
            self.assertEqual(len(byml_codec.dump(doc)), len(vanilla_tag_raw))
            self.assertEqual(
                rsdb_tag.build_rank_table(
                    doc['root']['BitTable'],
                    len(doc['root']['PathList']) // 3,
                    len(tag_list),
                ),
                doc['root']['RankTable'],
            )
            reencoded_vanilla = rsdb_tag.encode_tag_table(doc, tag_list, entries, keep_triples=keep_triples)
            self.assertEqual(byml_codec.load(reencoded_vanilla), doc)

            actor_info_doc = byml_codec.load(decompress(nup.read(members[RSDB_FILES['ActorInfo']]), dic))
            pouch_info_doc = byml_codec.load(decompress(nup.read(members[RSDB_FILES['PouchActorInfo']]), dic))
            base_ai_row = next(r for r in actor_info_doc['root'] if r['__RowId'] == 'Obj_Pot_A_01')
            base_pouch_row = next(r for r in pouch_info_doc['root'] if r['__RowId'] == 'Obj_Rupee_Green')

            pot_pack = dict(sarc(decompress(nup.read(members['Pack/Actor/Obj_Pot_A_01.pack.zs']), dic)))
            crate_pack = dict(sarc(decompress(nup.read(members['Pack/Actor/Obj_BrokenBox_A_01.pack.zs']), dic)))
            rupee_pack = decompress(nup.read(members['Pack/Actor/Obj_Rupee_Green.pack.zs']), dic)
            heart_pack = decompress(nup.read(members['Pack/Actor/Obj_Heart.pack.zs']), dic)
            medal_pack = decompress(nup.read(members['Pack/Actor/Item_Medal_Forest.pack.zs']), dic)

            pot_clone = dict(pot_pack)
            pot_clone['Actor/Obj_RandoSource_backalleypot0001.engine__actor__ActorParam.bgyml'] = byml_codec.dump({
                'endian': '<',
                'version': 7,
                'root': {'$parent': 'Work/Actor/Obj_Pot_A_01.engine__actor__ActorParam.gyml', 'Components': {}},
            })
            crate_clone = dict(crate_pack)
            crate_clone['Actor/Obj_RandoSource_guardcrate000001.engine__actor__ActorParam.bgyml'] = byml_codec.dump({
                'endian': '<',
                'version': 7,
                'root': {'$parent': 'Work/Actor/Obj_BrokenBox_A_01.engine__actor__ActorParam.gyml', 'Components': {}},
            })

            new_files = {
                'Pack/Actor/Obj_RandoSource_backalleypot0001.pack.zs': (
                    byml_codec.build_sarc(pot_clone),
                    'Pack/Actor/Obj_Pot_A_01.pack.zs',
                ),
                'Pack/Actor/Obj_RandoSource_guardcrate000001.pack.zs': (
                    byml_codec.build_sarc(crate_clone),
                    'Pack/Actor/Obj_BrokenBox_A_01.pack.zs',
                ),
                'Pack/Actor/Item_Soul_Stalfos.pack.zs': (medal_pack, 'Pack/Actor/Item_Medal_Forest.pack.zs'),
                'Pack/Actor/Obj_Rando_Item_Soul_Stalfos.pack.zs': (medal_pack, 'Pack/Actor/Obj_Token_Gold.pack.zs'),
                'Pack/Actor/Obj_Heart_GS.pack.zs': (heart_pack, 'Pack/Actor/Obj_Token_Gold.pack.zs'),
            }
            custom_actors = [
                'Obj_RandoSource_backalleypot0001',
                'Obj_RandoSource_guardcrate000001',
                'Item_Soul_Stalfos',
                'Obj_Rando_Item_Soul_Stalfos',
                'Obj_Heart_GS',
            ]
            market_actors = []
            for idx in range(54):
                once_name = f'Obj_RandoOnce_market{idx:010d}'
                tpl = (
                    'Pack/Actor/Obj_Rando_Item_Soul_Stalfos.pack.zs'
                    if idx == 0
                    else ('Pack/Actor/Obj_Heart.pack.zs' if idx == 1 else 'Pack/Actor/Obj_Rupee_Green.pack.zs')
                )
                new_files[f'Pack/Actor/{once_name}.pack.zs'] = (rupee_pack, tpl)
                custom_actors.append(once_name)
                market_actors.append({
                    'Gyaml': 'Obj_RandoSource_backalleypot0001' if idx < 3 else 'Obj_Pot_A_01',
                    'Hash': 10000 + idx,
                    'Dynamic': {'Drop__DropActor': once_name},
                })
            for idx, chest_item in enumerate((
                'Item_Medal_Forest', 'Item_Stone_Fire', 'Item_Ocarina_Fairy', 'Item_Mask_Keaton',
                'Item_Wallet_Medium', 'Item_Bottle', 'Obj_Heart_Container', 'Dm_Item_Sheik_Harp',
                'Item_Scale_Silver', 'Item_Quiver_Medium', 'Item_BulletBag_Large', 'Item_ClaimCheck',
                'Item_MagicBean', 'Item_PoacherSaw', 'Item_Soul_Stalfos',
            )):
                market_actors.append({
                    'Gyaml': 'Obj_HrlCity_Shop_TBox_A_01',
                    'Hash': 20000 + idx,
                    'Dynamic': {'Drop__DropActor': chest_item},
                })

            for ca in custom_actors:
                row = dict(base_ai_row, __RowId=ca)
                actor_info_doc['root'].append(row)
                if not ca.startswith('Obj_RandoSource_'):
                    pouch_info_doc['root'].append(dict(base_pouch_row, __RowId=ca))

            extra_raw = {
                RSDB_FILES['ActorInfo']: byml_codec.dump(actor_info_doc),
                RSDB_FILES['PouchActorInfo']: byml_codec.dump(pouch_info_doc),
            }
            raw_maps = {
                'Banc/Market/Market_Child_Static.bcett.byml.zs': byml_codec.dump({
                    'endian': '<',
                    'version': 7,
                    'root': {'Actors': market_actors},
                }),
            }

            stats = rsdb_tag.apply(
                extra_raw,
                raw_maps,
                new_files,
                lambda p: decompress(nup.read(members[p]), dic),
            )
            self.assertGreaterEqual(stats['drop_actors_tagged'], 57)
            self.assertGreaterEqual(stats['vanilla_drop_actors_tagged'], 10)
            self.assertEqual(stats['source_actors_cloned'], 2)

            out_doc, out_tl, out_entries, _ = rsdb_tag.decode_tag_table(extra_raw[rsdb_tag.RSDB_TAG])
            out_pl = out_doc['root']['PathList']
            concat = [out_pl[3 * i] + out_pl[3 * i + 1] + out_pl[3 * i + 2] for i in range(len(out_pl) // 3)]
            self.assertEqual(concat, sorted(concat))
            self.assertEqual(
                out_doc['root']['RankTable'],
                rsdb_tag.build_rank_table(out_doc['root']['BitTable'], len(out_pl) // 3, len(out_tl)),
            )

            reserved_slots = 0
            for act in Byml(raw_maps['Banc/Market/Market_Child_Static.bcett.byml.zs']).root['Actors']:
                da = act['Dynamic']['Drop__DropActor']
                if da in rsdb_tag.SHARE_PRELOAD_ACTORS:
                    continue
                if rsdb_tag.SKIP_DROP_PRELOAD_TAG in out_entries.get(rsdb_tag.actor_triple(da), ()):
                    continue
                reserved_slots += 1
            self.assertEqual(reserved_slots, 0)

            self.assertEqual(
                out_entries[rsdb_tag.actor_triple('Obj_RandoSource_backalleypot0001')],
                entries[rsdb_tag.actor_triple('Obj_Pot_A_01')],
            )
            self.assertNotIn(
                'skipDropPreLoad',
                out_entries[rsdb_tag.actor_triple('Obj_RandoSource_backalleypot0001')],
            )
            self.assertEqual(
                out_entries[rsdb_tag.actor_triple('Obj_RandoSource_guardcrate000001')],
                entries[rsdb_tag.actor_triple('Obj_BrokenBox_A_01')],
            )
            self.assertEqual(
                out_entries[rsdb_tag.actor_triple('Obj_Rando_Item_Soul_Stalfos')],
                {'skipDropPreLoad'},
            )
            self.assertNotIn('GhostNpc', out_entries[rsdb_tag.actor_triple('Obj_RandoOnce_market0000000000')])
            self.assertEqual(
                out_entries[rsdb_tag.actor_triple('Obj_RandoOnce_market0000000001')],
                {'LifeHearingItem', 'Rupee', 'skipDropPreLoad'},
            )
            self.assertEqual(
                out_entries[rsdb_tag.actor_triple('Obj_RandoOnce_market0000000002')],
                {'Rupee', 'skipDropPreLoad'},
            )
            self.assertEqual(
                out_entries[rsdb_tag.actor_triple('Obj_Heart_GS')],
                {'LifeHearingItem', 'Rupee', 'Token_Gold', 'skipDropPreLoad'},
            )
        finally:
            nup.stream.close()


if __name__ == '__main__':
    unittest.main()
