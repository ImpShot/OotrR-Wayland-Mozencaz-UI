"""Free scarecrow: the player's ocarina calls Pierre in his areas (patching/free_scarecrow.py)."""
import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest

from oot_rando.formats.evfl_tools import event_params_of, params_by_event, parse_flow
from oot_rando.logic import rando_options
from oot_rando.patching import free_scarecrow

NUP = os.environ.get('OOT_NUP')


class OptionTests(unittest.TestCase):
    def test_option_is_offered_and_off_by_default(self):
        option = rando_options.BY_NAME['free_scarecrow']
        self.assertFalse(option.default)
        self.assertEqual(rando_options.validate({'free_scarecrow': True})['free_scarecrow'], True)

    def test_logic_setting_follows_the_option(self):
        options = rando_options.validate({'free_scarecrow': True})
        self.assertTrue(rando_options.ap_settings(options, False)['free_scarecrow'])


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class WithGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        nup = Nup(NUP)
        try:
            d, m = dictionaries(nup), effective_members(nup)
            cls.raw = decompress(nup.read(m[free_scarecrow.FLOW_PATH]), d)
        finally:
            nup.stream.close()

    def test_ocarina_calls_pierre_until_he_stands_there(self):
        patched, report = free_scarecrow.patch_flow(self.raw)
        self.assertEqual(sorted(report['spots'].values()), sorted(free_scarecrow.SPOTS))
        chart = parse_flow(patched).flowchart
        events = {e.name: e for e in chart.events}
        entry = next(e for e in chart.entry_points if e.name == free_scarecrow.ENTRY)
        area = entry.main_event.v
        self.assertEqual(area.name, free_scarecrow.PREFIX)
        self.assertEqual(area.data.actor_query.v.v, free_scarecrow.AREA_QUERY)
        play = area.data.cases[0].v
        self.assertEqual(play.data.entry_point_name, free_scarecrow.PLAY_FREE)
        for case, spot in report['spots'].items():
            guard = area.data.cases[case].v
            self.assertEqual(event_params_of(guard)['GameDataName'], free_scarecrow.SPOTS[spot])
            self.assertIs(guard.data.cases[0].v, play)                     # Pierre already there
            self.assertEqual(event_params_of(guard.data.cases[1].v)['EventName'], spot)
        # Every spot of the game is covered, Lake Hylia 01 (the laboratory) included.
        self.assertEqual(set(area.data.cases), set(report['spots']) | {0})
        self.assertIn('AppearPierre_ByScarecrowSong', report['spots'].values())
        # Only new events: every vanilla parameter kept, the native song path untouched.
        before, after = params_by_event(parse_flow(self.raw)), params_by_event(parse_flow(patched))
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(events['Event137'].data.cases[12].v.name, 'Event135')
        with self.assertRaises(ValueError):
            free_scarecrow.patch_flow(patched)

    def test_applies_over_the_song_teaching_entries(self):
        from oot_rando.patching.song_adapter import add_teaching_entries
        patched, _ = free_scarecrow.patch_flow(add_teaching_entries(self.raw))
        names = {e.name for e in parse_flow(patched).flowchart.entry_points}
        self.assertIn('RandoLearningPlayAuto', names)


if __name__ == '__main__':
    unittest.main()
