import _src_path  # noqa: F401  (src on sys.path)
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from oot_rando.tracker.auto_tracker import TrackerSession
from oot_rando.randomizer.randomizer_core import Settings, settings_identity, GENERATOR_VERSION, ADAPTER_VERSION
from oot_rando.patching.randomize_kokiri import TITLE, BUILD


class AutoTrackerTests(unittest.TestCase):
    def make_session(self, base):
        root = base / 'seed'
        (root / 'romfs').mkdir(parents=True)
        (root / 'romfs' / 'resource').write_bytes(b'unchanged')
        settings = Settings('auto-test')
        ident = settings_identity(settings)
        checks = [{'id': 'chest', 'name': 'Chest', 'region': 'Kokiri'},
                  {'id': 'future', 'name': 'Other chest', 'region': 'Kokiri'}]
        metadata = {'schema_version': 1, 'seed_id': ident, 'seed_marker': '100', 'inventory': [],
                    'known_bool64': ['10', '11'], 'checks': {
                        'chest': {'collection': {'type': 'bool64', 'hash': '10'}, 'reward': 'Hookshot',
                                  'item': 'Progressive Hookshot', 'logic': 'exact', 'location': 'Remake|chest'},
                        'future': {'collection': {'type': 'bool64', 'hash': '11'}, 'reward': 'SECRET',
                                   'item': 'Bow', 'logic': 'exact', 'location': 'Remake|future'}}}
        tracking = json.dumps(metadata).encode()
        (root / 'tracking.json').write_bytes(tracking)
        manifest = {'schema_version': 1, 'title_id': TITLE, 'build_id': BUILD,
                    'generator_version': GENERATOR_VERSION, 'adapter_version': ADAPTER_VERSION,
                    'seed_id': ident, 'settings': settings.to_dict(),
                    'files': {'resource': {'size': 9, 'sha256': hashlib.sha256(b'unchanged').hexdigest()}},
                    'tracking': {'sha256': hashlib.sha256(tracking).hexdigest()}}
        (root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        (root / 'checks.json').write_text(json.dumps({'seed_id': ident, 'checks': checks}), encoding='utf-8')
        return TrackerSession(root, 'test', save_path=str(base / 'progress.sav'))

    def snapshot(self, flags=(10,), marker=True, fingerprint='one'):
        return {'bool': {100: marker}, 'bool64': dict.fromkeys(flags, True), 'bool64_complete': True,
                'int': {}, 'strings': {}, 'sha256': fingerprint, 'mtime_ns': 1_700_000_000_000_000_000}

    def test_reward_is_revealed_only_after_observed_collection_and_rollback_removes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                self.assertEqual(session.refresh()['automatic'], 1)
            self.assertEqual(session.check_state('chest')['reward'], 'Hookshot')
            self.assertEqual(session.check_state('future')['reward'], '')
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot(flags=(), fingerprint='older')):
                session.refresh()
            self.assertFalse(session.completed)
            self.assertEqual(session.check_state('chest')['reward'], '')

    def test_foreign_seed_does_not_inherit_previous_collection(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                session.refresh()
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot(marker=False)):
                status = session.refresh()
            self.assertFalse(session.completed)
            self.assertIn('not linked', status['status'])

    def test_transient_error_keeps_last_good_state_and_recovers_even_without_new_save(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                good = session.refresh()
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', side_effect=OSError('busy')):
                self.assertIn('last state kept', session.refresh()['status'])
            self.assertIn('chest', session.completed)
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                self.assertEqual(session.refresh(), good)

    def test_archipelago_goal_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            session.metadata['goal_marker'] = '200'
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                session.refresh()
            self.assertFalse(session.goal_reached)
            won = self.snapshot(fingerprint='won')
            won['bool'][200] = True
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=won):
                session.refresh()
            self.assertTrue(session.goal_reached)
            # Back at the title (flag unsaved): the goal stays reached for this save.
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot(fingerprint='x')):
                session.refresh()
            self.assertTrue(session.goal_reached)

    def test_unknown_sparse_key_is_not_treated_as_uncollected(self):
        self.assertIsNone(TrackerSession._collected({'type': 'bool64', 'hash': '123'},
                          self.snapshot(), {'known_bool64': ['10']}))

    def test_rows_without_a_saved_flag_are_marked_not_tracked(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            session.metadata['checks']['future']['collection'] = None   # e.g. a vanilla NPC gift
            self.assertFalse(session.check_state('chest')['untracked'])
            self.assertTrue(session.check_state('future')['untracked'])
            session.metadata = None   # a seed without tracking data: nothing is known to be untracked
            self.assertFalse(session.check_state('future')['untracked'])

    def test_access_search_never_receives_future_rewards(self):
        class Logic:
            referenced = set()
            virtual = {'Remake|chest': [], 'Remake|future': []}
            def location_names(self):
                return []
            def new_state(self, counts):
                return counts
            def sweep(self, placements, state):
                self_test.assertTrue(all(value is None for value in placements.values()))
                self_test.assertNotIn('Bow', state)
                return state, {'Remake|chest'}, []
        self_test = self
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            session._logic = Logic()
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                session.refresh()
            self.assertEqual(session.check_state('chest')['access'], 'available')
            self.assertEqual(session.check_state('future')['access'], 'blocked')


    def test_vanilla_and_area_checks_get_an_access_state(self):
        class Logic:
            referenced = set()
            virtual = {'Remake|area': ['Near', 'Far'], 'Remake|far': ['Far']}
            def location_names(self):
                return ['Near', 'Far', 'Vanilla Spot', 'Vanilla Far']
            def new_state(self, counts):
                return counts
            def sweep(self, placements, state):
                return state, {'Near', 'Vanilla Spot'}, []
            def accessible(self, state, member):
                return member == 'Near'
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            session.metadata['checks'].update({
                'ap#Vanilla Spot': {'collection': None, 'logic': 'vanilla', 'location': None},
                'ap#Vanilla Far': {'collection': None, 'logic': 'vanilla', 'location': None},
                'area': {'collection': None, 'logic': 'area', 'location': 'Remake|area'},
                'far': {'collection': None, 'logic': 'area', 'location': 'Remake|far'}})
            session._logic = Logic()
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                session.refresh()
            self.assertEqual(session.check_state('ap#Vanilla Spot')['access'], 'available')
            self.assertEqual(session.check_state('ap#Vanilla Far')['access'], 'blocked')
            self.assertEqual(session.check_state('area')['access'], 'partial')
            self.assertEqual(session.check_state('far')['access'], 'blocked')

    def test_adult_map_area_is_not_partial_while_only_the_child_gets_there(self):
        class Logic:
            referenced = {'Time Travel'}   # never observed in the save
            virtual = {'Remake|child_area': ['Child|Near', 'Far'], 'Remake|adult_area': ['Near', 'Adult|Near']}
            def location_names(self):
                return ['Near', 'Far']
            def new_state(self, counts):
                return counts
            def sweep(self, placements, state):
                return state, {'Near'}, []
            def accessible(self, state, member):
                if member == 'Adult|Near':
                    return state.get('Time Travel', 0) > 0
                return member in ('Near', 'Child|Near')
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            session.metadata['checks'].update({
                'child_area': {'collection': None, 'logic': 'area', 'location': 'Remake|child_area'},
                'adult_area': {'collection': None, 'logic': 'area', 'location': 'Remake|adult_area'}})
            session._logic = Logic()
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()):
                session.refresh()
            self.assertEqual(session.check_state('child_area')['access'], 'partial')
            # Not "partial": the adult part of the area may be reachable, the save cannot tell.
            self.assertEqual(session.check_state('adult_area')['access'], 'unknown')

    def test_live_ram_fallback_survives_corrupt_or_incomplete_disk_save(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            session.live = object()
            live_snap = self.snapshot(flags=(10,), fingerprint='live-ram-1')
            with patch('oot_rando.tracker.auto_tracker.load_snapshot', side_effect=ValueError('Incomplete save tables.')), \
                 patch.object(session, '_live_only_snapshot', return_value=(live_snap, 'digest-1')):
                res = session.refresh()
            self.assertEqual(res['automatic'], 1)
            self.assertIn('chest', session.completed)
            self.assertEqual(session.check_state('chest')['reward'], 'Hookshot')

    def test_infer_banc_age_only_and_required_other_age_fallback(self):
        from oot_rando.tracker.auto_tracker import infer_banc_age_only
        from oot_rando.tracker.game_overlay import required_other_age

        self.assertEqual(infer_banc_age_only({'name': 'Kokiri Pot (child)'}), 'child')
        self.assertEqual(infer_banc_age_only({'name': 'Crate'}, {'places': [{'age': 'adult'}, {'age': 'adult'}]}), 'adult')
        self.assertIsNone(infer_banc_age_only({'name': 'Shared Crate'}, {'places': [{'age': 'child'}, {'age': 'adult'}]}))
        self.assertEqual(infer_banc_age_only({'id': 'GerudoTrainingGround#123', 'name': 'GTG Chest'}), 'adult')
        self.assertEqual(infer_banc_age_only({'id': 'BottomOfTheWell#123', 'name': 'Well Chest'}), 'child')
        self.assertIsNone(infer_banc_age_only({'id': 'DodongoCavern#123', 'name': 'DC Scarecrow'}))

        st = {'completed': False, 'access': 'available', 'available_ages': ()}
        self.assertEqual(
            required_other_age({'id': 'GerudoTrainingGround#123', 'name': 'GTG Chest'}, st, 'child'),
            'adult',
        )
        self.assertIsNone(
            required_other_age({'id': 'GerudoTrainingGround#123', 'name': 'GTG Chest'}, st, 'adult'),
        )
        self.assertEqual(
            required_other_age({'id': 'HyruleField#1', 'name': 'Tree'}, st, 'adult', {'places': [{'age': 'child'}]}),
            'child',
        )

    def test_ages_in_state_ignores_item_souls_tokens_and_demotes_opposite_age_banc_check(self):
        from collections import Counter
        from oot_rando.logic.rules import Logic
        from oot_rando.logic.world import World

        lg = Logic(World())
        lg.virtual['Remake|well_pitfall'] = [
            'Souls|Well Beamos Pitfall Room Chest',
            'Souls|Small Key (Bottom of the Well)',
        ]
        lg.virtual['Remake|zf_child_pot'] = ['Adult|ZF Hidden Cave Pot 1']
        lg.virtual['Remake|tot_child_only'] = ['Adult|Region|Temple of Time']

        with tempfile.TemporaryDirectory() as directory:
            session = self.make_session(Path(directory))
            session.checks.extend([
                {'id': 'BottomOfTheWell#pitfall', 'name': 'Well Pitfall Chest'},
                {'id': 'ZoraFountain#child_pot', 'name': 'ZF Pot (child)'},
                {'id': 'TempleOfTime#child_only', 'name': 'ToT Pot (child)'},
            ])
            session._banc_age_only['BottomOfTheWell#pitfall'] = 'child'
            session._banc_age_only['ZoraFountain#child_pot'] = 'child'
            session._banc_age_only['TempleOfTime#child_only'] = 'child'
            session.metadata['checks'].update({
                'BottomOfTheWell#pitfall': {'collection': None, 'logic': 'group', 'location': 'Remake|well_pitfall'},
                'ZoraFountain#child_pot': {'collection': None, 'logic': 'exact', 'location': 'Remake|zf_child_pot'},
                'TempleOfTime#child_only': {'collection': None, 'logic': 'exact', 'location': 'Remake|tot_child_only'},
            })
            session._logic = lg
            counts = Counter({
                'Open Forest': 1,
                'Kokiri Sword': 1,
                'Deku Shield': 1,
                'Slingshot': 1,
                'Song of Storms': 1,
                'Zeldas Lullaby': 1,
                'Ocarina': 1,
                'Bomb Bag': 1,
                'Small Key (Bottom of the Well)': 3,
                'Time Travel': 1,
                'Progressive Scale': 2,
                'Iron Boots': 1,
            })
            def fake_saved_counts(_snap, _meta, _ref, cnts, kn):
                cnts.update(counts)
                kn.update(counts)

            with patch('oot_rando.tracker.auto_tracker.load_snapshot', return_value=self.snapshot()), \
                 patch.object(session, 'saved_counts', side_effect=fake_saved_counts):
                session.refresh()
            pitfall_state = session.check_state('BottomOfTheWell#pitfall')
            self.assertEqual(pitfall_state['access'], 'available')
            self.assertEqual(pitfall_state['available_ages'], ('child',))
            # Adult-only virtual members on child-only Banc checks are demoted to blocked (both state-reachable & optimistic).
            self.assertEqual(session.check_state('ZoraFountain#child_pot')['access'], 'blocked')
            self.assertEqual(session.check_state('TempleOfTime#child_only')['access'], 'blocked')

    def test_group_cardinality_caps_across_all_cluster_gids_and_upgrader_souls_preservation(self):
        from oot_rando.logic.rules import Logic
        from oot_rando.logic.world import World
        from oot_rando.tracker.logic_upgrader import compute_group_cardinality_caps, upgrade_tracker_logic

        lg = Logic(World())
        lg.virtual['Remake|g1'] = ['Child|GC Maze Right Chest', 'Adult|GC Maze Left Chest']
        lg.virtual['Remake|g2'] = ['Adult|GC Maze Right Chest', 'Adult|GC Maze Left Chest']
        meta = {
            'checks': {
                'GoronCity#1': {'logic': 'group', 'location': 'Remake|g1'},
                'GoronCity#2': {'logic': 'group', 'location': 'Remake|g2'},
            }
        }
        # Child with Bomb Bag reaches Child|GC Maze Right Chest on g1 even if Adult has no Hammer/Time Travel on g2.
        st_now, _, _ = lg.sweep({}, lg.new_state({'Bomb Bag': 1}))
        st_best, _, _ = lg.sweep({}, lg.new_state({'Bomb Bag': 1, 'Time Travel': 1, 'Megaton Hammer': 1}))
        result = {'GoronCity#1': 'partial', 'GoronCity#2': 'partial'}
        caps = compute_group_cardinality_caps(lg, st_now, st_best, meta, set(), result)
        self.assertEqual(caps['GoronCity#1'][1], 1)
        self.assertEqual(caps['GoronCity#2'][1], 1)

        # Once 1 of the 2 checks is completed, remaining open count drops to 0 -> unknown (since best reaches 2).
        result2 = {'GoronCity#1': 'available', 'GoronCity#2': 'partial'}
        compute_group_cardinality_caps(lg, st_now, st_best, meta, {'GoronCity#1'}, result2)
        self.assertEqual(result2['GoronCity#2'], 'unknown')

        # Verify upgrade_tracker_logic preserves Souls| guards on area checks and upgrades single-age crate events.
        lg2 = Logic(World())
        lg2.virtual['Remake|HyruleCastle#crates#1'] = ['Region|Market', 'Souls|Can Break Crate']
        up_checks = [{'id': 'HyruleCastle#crates#1', 'name': 'Castle Crate (child)', 'places': [{'age': 'child'}]}]
        up_meta = {'checks': {'HyruleCastle#crates#1': {'logic': 'area', 'location': 'Remake|HyruleCastle#crates#1'}}}
        upgrade_tracker_logic(up_checks, up_meta, lg2)
        self.assertIn('Souls|Child Can Break Crate', lg2.virtual['Remake|HyruleCastle#crates#1'])

    def test_saved_rupee_is_checked_off_by_its_seen_flag_when_asked(self):
        """A pot's rupee kept for later (full wallet) sets only its seen flag: the row is done
        with "Check off saved rupees and hearts", not without it (Discord 03/12)."""
        session = TrackerSession.__new__(TrackerSession)
        import threading
        session._lock, session._fingerprint, session.metadata = threading.RLock(), 'old', {}
        session._check_off_saved = True
        row = {'collection': {'type': 'bool', 'hash': '7'}, 'seen': {'type': 'bool', 'hash': '8'}}
        kept = {'bool': {7: False, 8: True}}
        self.assertTrue(session._row_collected(row, kept))
        session.check_off_saved = False
        self.assertIsNone(session._fingerprint)         # read again with the new choice
        self.assertFalse(session._row_collected(row, kept))
        self.assertTrue(session._row_collected(row, {'bool': {7: True, 8: True}}))
        # Older seeds: no seen flag, only the check's own.
        session.check_off_saved = True
        self.assertFalse(session._row_collected({'collection': row['collection']}, kept))


if __name__ == '__main__':
    unittest.main()
