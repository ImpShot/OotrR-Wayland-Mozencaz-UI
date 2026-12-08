"""Regression & full-catalog parity tests for Bombchu/Bomb Bag gating, remake grottos, tracker areas, and debugger."""
import _src_path  # noqa: F401
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from oot_rando.catalog.hashing import murmur3
from oot_rando.debugger.engine import LogicDebuggerEngine
from oot_rando.game.extra_sources import AFTER_GANONDORF
from oot_rando.logic.rules import Logic
from oot_rando.logic.world import World
from oot_rando.tracker import game_overlay
from oot_rando.tracker.auto_tracker import (
    BOMBCHU_STOCK_INT_HASH,
    CURRENT_BANC_STR_HASH,
    PLAYER_CURRENT_POS_VEC_HASH,
    RUPEE_INT_HASH,
    TrackerSession,
    resolve_current_area,
    resolve_snapshot_inventory,
)
from oot_rando.tracker.logic_upgrader import upgrade_tracker_logic

NUP = os.environ.get('OOT_NUP')


class BombchuGrottoAndTrackerParityTest(unittest.TestCase):
    def test_bombchus_without_bomb_bag_never_unlock_explosives_or_llr_grotto(self):
        world = World()
        for bombchus_in_logic in (False, True):
            logic = Logic(world, {'bombchus_in_logic': bombchus_in_logic, 'open_forest': 'open'})
            placements = {loc: None for loc in logic.location_names()}
            base_items = {'Kokiri Sword': 1, 'Ocarina': 1, 'Eponas Song': 1, 'Song of Time': 1}
            _, avail_base, _ = logic.sweep(placements, logic.new_state(dict(base_items)))

            chu_only = dict(base_items)
            chu_only.update({
                'Bombchus': 1,
                'Bombchus (5)': 1,
                'Bombchus (10)': 1,
                'Bombchus (20)': 1,
                'Buy Bombchu (5)': 1,
                'Buy Bombchu (10)': 1,
                'Buy Bombchu (20)': 1,
                'Bombchu Drop': 1,
            })
            state_chu, avail_chu, _ = logic.sweep(placements, logic.new_state(chu_only))
            self.assertEqual(
                avail_chu - avail_base,
                set(),
                f'Bombchus without Bomb Bag unlocked locations (bombchus_in_logic={bombchus_in_logic})',
            )
            self.assertNotIn('LLR Grotto', state_chu.reached['child'])
            self.assertNotIn('LLR Grotto', state_chu.reached['adult'])

            with_bag = dict(base_items, **{'Bomb Bag': 1})
            state_bag, _, _ = logic.sweep(placements, logic.new_state(with_bag))
            self.assertIn('LLR Grotto', state_bag.reached['child'])

    def test_remake_grotto_cover_rules_match_game_nup(self):
        world = World()
        logic = Logic(world, {'open_forest': 'open', 'open_kakariko': 'open', 'open_door_of_time': True})
        placements = {loc: None for loc in logic.location_names()}
        base = {
            'Kokiri Sword': 1,
            'Ocarina': 1,
            'Sarias Song': 1,
            'Zeldas Lullaby': 1,
            'Progressive Scale': 1,
            'Stone of Agony': 1,
        }

        # Bomb-covered grottos in 2026 remake: LLR Grotto, SFM Storms Grotto, ZD Storms Grotto, Kak Redead Grotto
        st_storms, _, _ = logic.sweep(placements, logic.new_state({**base, 'Song of Storms': 1}))
        self.assertNotIn('LLR Grotto', st_storms.reached['child'])
        self.assertNotIn('SFM Storms Grotto', st_storms.reached['child'])
        self.assertNotIn('SFM Storms Grotto', st_storms.reached['adult'])
        self.assertNotIn('ZD Storms Grotto', st_storms.reached['child'])
        self.assertNotIn('Kak Redead Grotto', st_storms.reached['child'])
        # Song of Storms grottos in 2026 remake: HF Near Kak Grotto, HF Tektite Grotto, SFM Wolfos Grotto
        self.assertIn('HF Near Kak Grotto', st_storms.reached['child'])
        self.assertIn('HF Tektite Grotto', st_storms.reached['child'])
        self.assertIn('SFM Wolfos Grotto', st_storms.reached['child'])

        st_bombs, _, _ = logic.sweep(placements, logic.new_state({**base, 'Bomb Bag': 1}))
        self.assertIn('LLR Grotto', st_bombs.reached['child'])
        self.assertIn('SFM Storms Grotto', st_bombs.reached['child'])
        self.assertIn('ZD Storms Grotto', st_bombs.reached['child'])
        self.assertIn('Kak Redead Grotto', st_bombs.reached['child'])
        self.assertNotIn('HF Near Kak Grotto', st_bombs.reached['child'])
        self.assertNotIn('HF Tektite Grotto', st_bombs.reached['child'])
        self.assertNotIn('SFM Wolfos Grotto', st_bombs.reached['child'])

    def test_tracker_suppresses_bombchus_without_bomb_bag_and_blocks_llr_grotto(self):
        with tempfile.TemporaryDirectory() as tmp:
            seed_dir = Path(tmp) / 'seed'
            seed_dir.mkdir()
            manifest = {
                'seed_id': 'chu-test',
                'tracking': True,
                'settings': {'full': {'open_forest': 'open', 'bombchus_in_logic': True}},
            }
            checks = {
                'checks': [
                    {
                        'id': 'HyruleField#pots#7629603093975129142',
                        'name': 'LLR Grotto Pot 1 (child)',
                        'region': 'Hyrule Field',
                        'randomized': True,
                    }
                ]
            }
            chu_hash = murmur3('IsGet.Item_Bombchu')
            bag_hash = murmur3('IsGet.Item_BombBag_Small')
            tracking = {
                'seed_marker': 999999,
                'inventory': [
                    {'item': 'Bombchus', 'hash': chu_hash, 'count': 1},
                    {'item': 'Bomb Bag', 'hash': bag_hash, 'count': 1},
                ],
                'checks': {
                    'HyruleField#pots#7629603093975129142': {
                        'item': 'Rupees (20)',
                        'logic': 'group',
                        'location': 'Remake|HyruleField#pots#7629603093975129142',
                    }
                },
                'logic': {
                    'settings': {'open_forest': 'open', 'bombchus_in_logic': True},
                    'exits': [],
                    'locations': {},
                    'virtual': {
                        'Remake|HyruleField#pots#7629603093975129142': ['Child|Region|LLR Grotto'],
                    },
                },
            }
            (seed_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            (seed_dir / 'checks.json').write_text(json.dumps(checks), encoding='utf-8')
            (seed_dir / 'tracking.json').write_text(json.dumps(tracking), encoding='utf-8')

            with patch('oot_rando.tracker.auto_tracker.read_artifact', return_value=(manifest, checks)):
                sess = TrackerSession(seed_dir, slot='test', manual_directory=Path(tmp) / 'man')

            snap_no_bag = {
                'bool': {999999: True, chu_hash: True, bag_hash: False},
                'bool64': {},
                'int': {BOMBCHU_STOCK_INT_HASH: 0},
                'enum': {},
                'strings': {},
                'vectors': {},
            }
            counts, known, _ = resolve_snapshot_inventory(snap_no_bag, sess.metadata, sess.manifest)
            self.assertEqual(counts.get('Bombchus', 0), 0)
            self.assertEqual(counts.get('Bomb Bag', 0), 0)
            self.assertIn('Bombchus', known)

            acc_no_bag = sess._availability(snap_no_bag, sess.metadata)
            self.assertEqual(acc_no_bag['HyruleField#pots#7629603093975129142'], 'blocked')

            snap_with_bag = {
                'bool': {999999: True, chu_hash: True, bag_hash: True},
                'bool64': {},
                'int': {BOMBCHU_STOCK_INT_HASH: 10},
                'enum': {},
                'strings': {},
                'vectors': {},
            }
            counts_bag, _, _ = resolve_snapshot_inventory(snap_with_bag, sess.metadata, sess.manifest)
            self.assertEqual(counts_bag.get('Bomb Bag', 0), 1)
            self.assertEqual(counts_bag.get('Bombchus', 0), 1)

            acc_with_bag = sess._availability(snap_with_bag, sess.metadata)
            self.assertEqual(acc_with_bag['HyruleField#pots#7629603093975129142'], 'available')

    def test_seamless_area_classification_llr_trees_and_spirit_hands(self):
        # HF Tree Beside LLR 1 & 2 stand outside Lon Lon Ranch east wall -> Hyrule Field
        area1, _ = resolve_current_area(
            {CURRENT_BANC_STR_HASH: 'HyruleField_Child'},
            vectors_map={PLAYER_CURRENT_POS_VEC_HASH: (-27.8, 150.3, 220.4)},
        )
        area2, _ = resolve_current_area(
            {CURRENT_BANC_STR_HASH: 'HyruleField_Child'},
            vectors_map={PLAYER_CURRENT_POS_VEC_HASH: (-31.2, 150.3, 218.0)},
        )
        self.assertEqual(area1, 'Hyrule Field')
        self.assertEqual(area2, 'Hyrule Field')

        # Wooden sign outside Lon Lon Ranch north gate (HF_talon_house_sign_1) -> Hyrule Field
        area_sign, _ = resolve_current_area(
            {CURRENT_BANC_STR_HASH: 'HyruleField_Child'},
            vectors_map={PLAYER_CURRENT_POS_VEC_HASH: (-56.621, 149.728, 181.382)},
        )
        self.assertEqual(area_sign, 'Hyrule Field')

        # Inside Lon Lon Ranch (LLR Grotto entrance & LLR courtyard past north gate) -> Lon Lon Ranch
        area_llr, _ = resolve_current_area(
            {CURRENT_BANC_STR_HASH: 'HyruleField_Child'},
            vectors_map={PLAYER_CURRENT_POS_VEC_HASH: (-36.4, 150.7, 290.7)},
        )
        self.assertEqual(area_llr, 'Lon Lon Ranch')
        area_llr_yard, _ = resolve_current_area(
            {CURRENT_BANC_STR_HASH: 'HyruleField_Child'},
            vectors_map={PLAYER_CURRENT_POS_VEC_HASH: (-55.7, 150.7, 192.5)},
        )
        self.assertEqual(area_llr_yard, 'Lon Lon Ranch')

        # Spirit Temple exterior hand chests on DesertColossus -> Spirit Temple
        area_hand, _ = resolve_current_area(
            {CURRENT_BANC_STR_HASH: 'DesertColossus_Adult'},
            vectors_map={PLAYER_CURRENT_POS_VEC_HASH: (-168.6, 113.25, -8.6)},
        )
        self.assertEqual(area_hand, 'Spirit Temple')

        # Normal Desert Colossus ground -> Desert Colossus
        area_col, _ = resolve_current_area(
            {CURRENT_BANC_STR_HASH: 'DesertColossus_Adult'},
            vectors_map={PLAYER_CURRENT_POS_VEC_HASH: (-115.5, 94.0, -26.7)},
        )
        self.assertEqual(area_col, 'Desert Colossus')

    def test_legacy_kakariko_beehives_upgraded_to_redead_grotto(self):
        world = World()
        logic = Logic(world, {'open_forest': 'open'})
        vkey = 'Remake|KakarikoVillage#beehives#12345'
        logic.virtual = {vkey: ['Child|Region|Kak Open Grotto', 'Souls|Kak Grotto Beehives Breakable']}
        meta = {
            'checks': {
                'KakarikoVillage#beehives#12345': {
                    'logic': 'group',
                    'location': vkey,
                }
            }
        }
        checks = [{'id': 'KakarikoVillage#beehives#12345', 'name': 'KaK Skullhouse Grotto Hive 1 (child)'}]
        upgrade_tracker_logic(checks, meta, logic)
        self.assertIn('Child|Region|Kak Redead Grotto', logic.virtual[vkey])
        self.assertNotIn('Child|Region|Kak Open Grotto', logic.virtual[vkey])

    def test_logic_debugger_surfaces_stale_bridge_label_rupee_filter_bombchu_no_bag_and_wallet_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / 'profile'
            seed_dir = prof / 'mods' / 'ImpShot_Seed'
            comp_src = prof / 'mods' / 'impshot-companion' / 'src'
            seed_dir.mkdir(parents=True)
            comp_src.mkdir(parents=True)

            (prof / 'profile.json').write_text(
                json.dumps({
                    'impshot': {'adventure_name': 'soulstest'},
                    'overlay': {'ignore_low_priority_rupees': True},
                }),
                encoding='utf-8',
            )
            (comp_src / 'bridge_state.json').write_text(
                json.dumps({'tracker': {'seed_label': 'lucyinthesky'}}),
                encoding='utf-8',
            )

            gv_hash = 15856256242099990922
            chu_hash = murmur3('IsGet.Item_Bombchu')
            manifest = {'seed_id': 'dbg-test', 'name': 'soulstest', 'tracking': True}
            checks = {
                'checks': [
                    {
                        'id': f'GerudoValley#{gv_hash}',
                        'name': 'GV Ledge Chest',
                        'region': 'Gerudo Valley',
                        'randomized': True,
                    }
                ]
            }
            tracking = {
                'seed_marker': 777777,
                'inventory': [{'item': 'Bombchus', 'hash': chu_hash, 'count': 1}],
                'checks': {
                    f'GerudoValley#{gv_hash}': {
                        'item': 'Rupees (20)',
                        'actor': 'TBox_Rupee_Red',
                        'logic': 'group',
                        'location': f'Remake|GerudoValley#{gv_hash}',
                        'collection': {'type': 'bool64', 'hash': gv_hash},
                    }
                },
                'logic': {
                    'settings': {'open_forest': 'open'},
                    'exits': [],
                    'locations': {},
                    'virtual': {f'Remake|GerudoValley#{gv_hash}': ['Souls|GV Ledge Chest']},
                },
            }
            (seed_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            (seed_dir / 'checks.json').write_text(json.dumps(checks), encoding='utf-8')
            (seed_dir / 'tracking.json').write_text(json.dumps(tracking), encoding='utf-8')

            eng = LogicDebuggerEngine(seed_dir=seed_dir, log_dir=Path(tmp) / 'logs')
            codes = {iss.code for iss in eng.index.static_issues}
            self.assertIn('STALE_BRIDGE_SEED_LABEL', codes)
            self.assertIn('OVERLAY_RUPEE_FILTER_ACTIVE', codes)

            snap1 = {
                'bool': {777777: True, chu_hash: True, murmur3('Sequence_IsChildhood'): True},
                'bool64': {gv_hash: False},
                'int': {RUPEE_INT_HASH: 190, BOMBCHU_STOCK_INT_HASH: 0},
                'enum': {},
                'strings': {CURRENT_BANC_STR_HASH: 'GerudoValley_Child'},
                'vectors': {},
            }
            ev1 = eng.poll_once(snapshot_override=snap1)
            self.assertTrue(any('Bombchus obtained without a Bomb Bag' in e.summary for e in ev1))

            snap2 = {
                'bool': {777777: True, chu_hash: True, murmur3('Sequence_IsChildhood'): True},
                'bool64': {gv_hash: True},
                'int': {RUPEE_INT_HASH: 200, BOMBCHU_STOCK_INT_HASH: 0},
                'enum': {},
                'strings': {CURRENT_BANC_STR_HASH: 'GerudoValley_Child'},
                'vectors': {},
            }
            ev2 = eng.poll_once(snapshot_override=snap2)
            self.assertTrue(any('WALLET-CAPPED: +10r of +20r @ 200r cap' in e.summary for e in ev2))

    @unittest.skipUnless(NUP, 'OOT_NUP not set')
    def test_full_catalog_100_percent_logic_age_area_and_grotto_parity(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.extra_sources import scan_world
        from oot_rando.game.tracking_metadata import ZONE_LABELS, build_tracking
        from oot_rando.game.world_maps import effective_members
        from oot_rando.logic import rando_options
        from oot_rando.randomizer import full_randomizer

        opts = dict(rando_options.preset('everything'))
        opts.update({
            'shuffle_rocks': True,
            'shuffle_beehives': True,
            'shuffle_freestanding_items': 'all',
            'shuffle_cows': True,
            'shopsanity': 'random',
            'shuffle_scrubs': 'regular',
            'tokensanity': 'all',
            'multi_piece_forging': True,
            'shuffle_enemy_spawns': 'all',
        })

        nup = Nup(NUP)
        try:
            dicts = dictionaries(nup)
            members = effective_members(nup)
            _, groups, enemies, extra = scan_world(nup, dicts, members)
            plan = full_randomizer.plan(World(), opts, groups, enemies, 'parity-audit', extra=extra)
            tracking_doc = build_tracking(
                'parity-audit',
                plan['checks'],
                plan,
                lambda p: decompress(nup.read(members[p]), dicts),
            )
        finally:
            nup.stream.close()

        with tempfile.TemporaryDirectory() as tmp:
            seed_dir = Path(tmp) / 'seed'
            seed_dir.mkdir()
            manifest = {'seed_id': 'parity-audit', 'tracking': True, 'settings': {'full': opts}}
            checks_doc = {'checks': plan['checks']}
            (seed_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            (seed_dir / 'checks.json').write_text(json.dumps(checks_doc), encoding='utf-8')
            (seed_dir / 'tracking.json').write_text(json.dumps(tracking_doc), encoding='utf-8')

            with patch('oot_rando.tracker.auto_tracker.read_artifact', return_value=(manifest, checks_doc)):
                sess = TrackerSession(seed_dir, slot='audit', manual_directory=Path(tmp) / 'man')

            logic = sess._get_logic()
            self.assertIsNotNone(logic)
            ages_map = sess.logic_ages()
            all_areas = sorted(set(ZONE_LABELS.values()))

            unknown_or_junk = []
            empty_ages = []
            bad_area_match = []
            for chk in plan['checks']:
                if chk.get('randomized') is False:
                    continue
                cid = chk['id']
                if cid.startswith('DreamWorld#') or cid in AFTER_GANONDORF:
                    continue
                row = sess.metadata['checks'].get(cid) or {}
                loc = sess.logic_location(cid, row)
                if not loc or row.get('logic') in ('junk', 'area'):
                    unknown_or_junk.append((cid, row.get('logic'), loc))
                if not ages_map.get(cid):
                    empty_ages.append(cid)
                matched = [a for a in all_areas if game_overlay.check_matches_overlay_area(chk, a)]
                if len(matched) != 1:
                    bad_area_match.append((cid, chk.get('region'), matched))

            self.assertEqual(unknown_or_junk, [], f'Playable checks with junk/area/missing logic: {unknown_or_junk[:10]}')
            self.assertEqual(empty_ages, [], f'Playable checks with empty logic_ages: {empty_ages[:10]}')
            self.assertEqual(bad_area_match, [], f'Checks matching !=1 overlay area: {bad_area_match[:10]}')


if __name__ == '__main__':
    unittest.main()
