"""Biggoron's sword without the three-day wait (patching/biggoron_forge.py). NUP tests need OOT_NUP."""
import _src_path  # noqa: F401
import os
import unittest

from oot_rando.formats.evfl_tools import params_by_event, parse_flow
from oot_rando.patching import biggoron_forge as forge
from oot_rando.patching import story_fixes

NUP = os.environ.get('OOT_NUP')


class Registered(unittest.TestCase):
    def test_always_a_story_fix(self):
        for gifts in ({}, {'goron': {'actor': 'x', 'flag': 'y'}}):
            fixes = {key: (path, fix) for path, key, fix in story_fixes.flow_fixes(
                story_fixes.STONE_SETS['vanilla'], gifts)}
            self.assertEqual(fixes['biggoron_no_wait'], (forge.FLOW, forge.skip_forge_wait))


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class GameFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        nup = Nup(NUP)
        try:
            cls.source = decompress(nup.read(nup.latest('romfs/' + forge.FLOW)), dictionaries(nup))
        finally:
            nup.stream.close()

    def test_the_game_waits_three_days(self):
        self.assertEqual(forge.gates(self.source), forge.GATES)

    def test_every_wait_takes_the_ready_branch_and_nothing_else_changes(self):
        raw, report = forge.skip_forge_wait(self.source)
        self.assertEqual(report['switches'], sorted(forge.GATES))
        before = {e.name: e for e in parse_flow(self.source).flowchart.events}
        after = {e.name: e for e in parse_flow(raw).flowchart.events}
        self.assertEqual(set(before), set(after))
        self.assertEqual(params_by_event(parse_flow(self.source)), params_by_event(parse_flow(raw)))
        for name, event in before.items():
            if hasattr(event.data, 'cases'):
                expected = {k: v.v.name if v.v else None for k, v in event.data.cases.items()}
                if name in forge.GATES:
                    expected = {0: forge.GATES[name][0], 1: forge.GATES[name][0]}
                self.assertEqual({k: v.v.name if v.v else None for k, v in after[name].data.cases.items()},
                                 expected, name)
        with self.assertRaises(ValueError):
            forge.skip_forge_wait(raw)

    def test_the_sword_follows_the_claim_check(self):
        # Showing the Claim Check: straight to the hand-over that gives the sword (the check).
        chart = {e.name: e for e in parse_flow(forge.skip_forge_wait(self.source)[0]).flowchart.events}
        seen, todo = set(), ['Event71']
        while todo:
            name = todo.pop()
            if name in seen or name not in chart:
                continue
            seen.add(name)
            data = chart[name].data
            nexts = [c.v for c in (getattr(data, 'cases', None) or {}).values()]
            nexts += [f.v for f in getattr(data, 'forks', None) or ()]
            nexts += [getattr(getattr(data, attr, None), 'v', None) for attr in ('nxt', 'join')]
            todo += [n.name for n in nexts if n is not None]
        self.assertIn('Event123', seen)
        self.assertNotIn('Event136', seen)        # no "come back later" lines


if __name__ == '__main__':
    unittest.main()
