"""Free Epona (patching/free_epona.py): Epona's Song alone makes Epona Link's horse."""
import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest

from oot_rando.formats.evfl_tools import case_target, event_params_of, parse_flow

NUP = os.environ.get('OOT_NUP')


class Option(unittest.TestCase):
    def test_world_option_between_kakariko_and_door_of_time(self):
        from oot_rando.logic import rando_options
        names = [o.name for o in rando_options.OPTIONS if o.tab == 'World']
        self.assertEqual(names[names.index('open_kakariko') + 1], 'free_epona')
        self.assertEqual(names[names.index('free_epona') + 1], 'open_door_of_time')
        option = rando_options.BY_NAME['free_epona']
        self.assertFalse(option.default)
        self.assertTrue(option.supported(True))
        self.assertIn('free_epona', rando_options.UNRECORDED)    # older seeds keep their identity
        self.assertIn('free_epona', rando_options.REMAKE_ONLY)
        self.assertEqual(option.experimental, ())

    def test_old_placeholder_is_gone_but_old_settings_still_load(self):
        from oot_rando.logic import rando_options
        self.assertNotIn('no_epona_race', rando_options.BY_NAME)
        values = rando_options.validate({'no_epona_race': False})
        self.assertNotIn('no_epona_race', values)

    def test_gui_lists_it_after_the_kakariko_gate(self):
        import ast
        from pathlib import Path
        source = (Path(_src_path.SRC) / 'oot_rando' / 'gui' / 'randomizer_gui.py').read_text(encoding='utf-8')
        self.assertIn("'open_kakariko', 'free_epona', 'open_door_of_time'", source)
        self.assertIn("'free_epona':", source)
        ast.parse(source)

    def test_logic_rides_with_the_song_alone(self):
        from oot_rando.logic.rules import FREE_EPONA_RIDE, Logic
        from oot_rando.logic.world import World
        world = World()
        vanilla = Logic(world, {'open_forest': 'open'})
        free = Logic(world, {'open_forest': 'open', 'free_epona': True})
        import ast
        dump = lambda logic: ast.dump(logic.helpers['can_ride_epona'][1])
        self.assertEqual(dump(free), ast.dump(free._parse(FREE_EPONA_RIDE)))
        self.assertNotEqual(dump(vanilla), dump(free))
        self.assertNotIn('Epona', FREE_EPONA_RIDE.replace('Eponas_Song', ''))


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class WithGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(NUP)
        d, m = dictionaries(cls.nup), effective_members(cls.nup)
        cls.read = staticmethod(lambda path: decompress(cls.nup.read(m[path]), d))

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def test_song_starts_the_event_then_calls_her(self):
        from oot_rando.patching import free_epona as fe
        raw, report = fe.song_owns_epona(self.read(fe.SONG_FLOW))
        self.assertEqual(report['event'], fe.OWN_EVENT)
        events = {e.name: e for e in parse_flow(raw).flowchart.events}
        owned = events[fe.OWNED_SWITCH]
        self.assertEqual(case_target(owned, 0).name, fe.OWNED_PATH)      # owned: unchanged
        check = case_target(owned, 1)
        self.assertEqual(check.name, fe.RIDE_CHECK)
        self.assertEqual(check.data.actor_query.v.v, 'EventQueryIsCurrentSceneEnableRide')
        self.assertEqual(case_target(check, 1).name, fe.UNOWNED_PATH)    # no riding here: vanilla
        spot = case_target(check, 0)
        self.assertEqual(spot.name, fe.SPOT_CHECK)                        # a spot she can reach
        self.assertEqual(spot.data.actor_query.v.v, 'EventQueryCheckPlayerState')
        self.assertEqual(event_params_of(spot), event_params_of(events[fe.CALL_SPOT]))
        self.assertEqual(case_target(spot, 1).name, fe.UNOWNED_PATH)
        start = case_target(spot, 0)
        self.assertEqual(event_params_of(start), fe.TRANSITION)
        prepare = start.data.nxt.v
        self.assertEqual(prepare.data.actor_action.v.v, 'EventTriggerStartToPrepareForCallOwnedHorse')
        self.assertEqual(event_params_of(prepare), event_params_of(events[fe.PREPARE_EVENT]))
        self.assertEqual(prepare.data.nxt.v.name, fe.OWNED_PATH)
        # The child branch and the other entries are untouched.
        vanilla = {e.name for e in parse_flow(self.read(fe.SONG_FLOW)).flowchart.events}
        self.assertEqual(set(events) - vanilla, {fe.RIDE_CHECK, fe.SPOT_CHECK, fe.START, fe.PREPARE})
        with self.assertRaises(ValueError):
            fe.song_owns_epona(raw)

    def test_own_event_has_no_epona_in_the_song_flow(self):
        from oot_rando.patching import free_epona as fe
        raw, _ = fe.song_owns_epona(self.read(fe.SONG_FLOW))
        self.assertNotIn(fe.EPONA, [str(a.identifier) for a in parse_flow(raw).flowchart.actors])
        own = fe.own_flow(self.read(fe.SONG_FLOW))
        fe.check_own_flow(own)
        chart = parse_flow(own).flowchart
        self.assertEqual(sorted(str(a.identifier) for a in chart.actors),
                         ['Animal_Epona_Adult', 'ChallengeSystemActor', 'GameSystemActor'])
        last = [e for e in chart.events if e.data.nxt.v is None]
        self.assertEqual([e.data.actor_action.v.v for e in last], ['EventTriggerRequestOwnedHorseForceChangeBanc'])

    def test_rows_and_ocarina_child_event(self):
        from oot_rando.formats.inspect_resources import Byml
        from oot_rando.patching import free_epona as fe
        from oot_rando.patching.event_info import add_child_events, new_subflows, new_transitions
        settings = self.read(fe.EVENT_SETTINGS)
        rows = {r['__RowId']: r for r in Byml(fe.event_row(settings)).root}
        self.assertEqual(rows[fe.OWN_EVENT]['FlowchartFileName'], 'Work/Event/EventFlow/RandoEponaOwn.evfc')
        self.assertEqual(rows[fe.OWN_EVENT]['EntryPointName'], fe.OWN_EVENT)
        info = fe.analyzed_row(self.read(fe.ANALYZED))
        song = self.read(fe.SONG_FLOW)
        changed = {'Dm_SY_Ocarina_EponaSong': fe.song_owns_epona(song)[0]}
        vanilla = lambda name: self.read(f'Event/EventFlow/{name}.bfevfl.zs') if name in (
            'Dm_SY_Ocarina_EponaSong', 'Dm_SY_Ocarina') else None
        self.assertEqual(new_subflows(changed, vanilla), {})
        added = new_transitions(changed, vanilla)
        self.assertEqual(added, {('Dm_SY_Ocarina_EponaSong', 'EponaSong'): {fe.OWN_EVENT}})
        patched, _ = add_child_events(info, Byml(settings).root, added,
                                      lambda name: changed.get(name) or vanilla(name))
        listed = {r['__RowId']: r for r in Byml(patched).root}
        self.assertIn(fe.OWN_EVENT, listed['Dm_SY_Ocarina']['ChildEventList'])
        self.assertNotIn('SubFlowList', listed[fe.OWN_EVENT])


if __name__ == '__main__':
    unittest.main()
