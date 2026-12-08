"""Big Poes to bring back: the collector's thresholds."""
import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest

from oot_rando.patching import big_poes
from oot_rando.formats.evfl_tools import parse_flow

NUP = os.environ.get('OOT_NUP')


class Units(unittest.TestCase):
    def test_thresholds(self):
        vanilla = big_poes.thresholds(10)
        self.assertEqual(vanilla['Event70'], (900, 900))
        self.assertTrue(all(vanilla[name] == (400, 400) for name in big_poes.FIRST_EVENTS))
        three = big_poes.thresholds(3, 2)
        self.assertEqual(three['Event70'], (900, 200))
        self.assertTrue(all(three[name] == (400, 100) for name in big_poes.FIRST_EVENTS))
        # 1st reward at one Big Poe: the 0 points held already match it.
        self.assertEqual(big_poes.thresholds(2, 1)['Event265'], (400, 0))
        for count, first in ((1, 1), (11, 5), ('3', 1), (True, 1), (5, 5), (5, 6), (10, 0)):
            with self.assertRaises(ValueError):
                big_poes.thresholds(count, first)

    def test_settings_keep_the_2nd_above_the_1st(self):
        from oot_rando.logic import rando_options
        values = rando_options.validate({})
        self.assertEqual((values['big_poe_first_count'], values['big_poe_count']), (5, 'vanilla'))   # 10, unshuffled
        with self.assertRaises(ValueError):
            rando_options.validate({'big_poe_first_count': 6, 'big_poe_count': 6})
        old = rando_options.validate({'big_poe_count': 3})        # a settings file from before
        self.assertEqual((old['big_poe_first_count'], old['big_poe_count']), (2, 3))

    def test_v085_seed_artifact_with_low_big_poe_count_reloads_cleanly(self):
        import hashlib
        import json
        import tempfile
        from pathlib import Path
        from oot_rando.patching.randomize_kokiri import BUILD, TITLE
        from oot_rando.randomizer import settings_string
        from oot_rando.randomizer.artifact import read_artifact, regeneration_settings
        from oot_rando.randomizer.randomizer_core import Settings

        for old_poe_count in (1, 3, 5):
            with self.subTest(old_poe_count=old_poe_count), tempfile.TemporaryDirectory() as tmp:
                sdir = Path(tmp) / 'OoT_Rando_v085'
                (sdir / 'romfs' / 'Dummy').mkdir(parents=True)
                dummy_bytes = b'test-resource'
                (sdir / 'romfs' / 'Dummy' / 'file.bin').write_bytes(dummy_bytes)
                raw_settings = {
                    'avoid_vanilla': True,
                    'categories': {k: False for k in Settings('-').to_dict()['categories']},
                    'excluded_checks': [],
                    'full': {'big_poe_count': old_poe_count},
                    'open_forest': True,
                    'pool': Settings('-').to_dict()['pool'],
                    'randomize_chests': False,
                    'seed': 'yoriichi-085',
                    'skip_auto_dialogues': True,
                    'skip_chest_cutscenes': True,
                    'skip_locked_cutscenes': True,
                }
                seed_id = hashlib.sha256(
                    json.dumps(
                        {'generator': '0.12.23', 'adapter': 'ap-glitchless-v5', 'settings': raw_settings},
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(',', ':'),
                    ).encode('utf-8')
                ).hexdigest()
                manifest = {
                    'schema_version': 1,
                    'generator_version': '0.12.23',
                    'adapter_version': 'ap-glitchless-v5',
                    'app_version': '0.8.5',
                    'seed_id': seed_id,
                    'title_id': TITLE,
                    'build_id': BUILD,
                    'settings': raw_settings,
                    'files': {
                        'Dummy/file.bin': {
                            'size': len(dummy_bytes),
                            'sha256': hashlib.sha256(dummy_bytes).hexdigest(),
                        }
                    },
                }
                (sdir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                (sdir / 'checks.json').write_text(
                    json.dumps({'seed_id': seed_id, 'checks': [{'id': 'c1', 'name': 'Check 1', 'region': 'Kokiri Forest'}]}),
                    encoding='utf-8',
                )
                loaded_manifest, loaded_checks = read_artifact(sdir)
                self.assertEqual(loaded_manifest['seed_id'], seed_id)
                self.assertEqual(len(loaded_checks['checks']), 1)
                regen = regeneration_settings(loaded_manifest, current_version='0.8.8-beta.1')
                self.assertIsNotNone(regen)
                encoded = settings_string.encode(Settings.from_dict(loaded_manifest['settings']))
                self.assertTrue(encoded.startswith('OOTR-'))
                decoded, _ver = settings_string.decode(encoded)
                self.assertEqual(decoded.seed, 'yoriichi-085')

    def test_random_counts_come_from_the_seed(self):
        from oot_rando.logic import rando_options
        fixed = rando_options.validate({'big_poe_first_count': 3, 'big_poe_count': 7})
        self.assertEqual(rando_options.big_poe_counts(fixed, 'a'), (3, 7))
        seen = set()
        for options in ({'big_poe_first_count': 'random', 'big_poe_count': 'random'},
                        {'big_poe_first_count': 'random', 'big_poe_count': 4},
                        {'big_poe_first_count': 8, 'big_poe_count': 'random'},
                        {'big_poe_first_count': 9, 'big_poe_count': 'random'}):
            values = rando_options.validate(options, supported_only=True)
            for key in map(str, range(200)):
                first, second = rando_options.big_poe_counts(values, key)
                self.assertTrue(1 <= first < second <= 10, (options, first, second))
                self.assertEqual(rando_options.big_poe_counts(values, key), (first, second))   # same seed, same counts
                if values['big_poe_first_count'] != 'random':
                    self.assertEqual(first, values['big_poe_first_count'])
                if values['big_poe_count'] != 'random':
                    self.assertEqual(second, values['big_poe_count'])
                seen.add((first, second))
        self.assertGreater(len(seen), 20)
        both = rando_options.validate({'big_poe_first_count': 'random', 'big_poe_count': 'random'})
        drawn = rando_options.with_big_poe_counts(both, 'k')
        self.assertEqual((drawn['big_poe_first_count'], drawn['big_poe_count']), rando_options.big_poe_counts(both, 'k'))
        # The short-lived switches of 01/12 still load.
        old = rando_options.validate({'big_poe_random': True, 'big_poe_first_random': False})
        self.assertEqual((old['big_poe_first_count'], old['big_poe_count']), (5, 'random'))
        with self.assertRaises(ValueError):
            rando_options.validate({'big_poe_first_count': 'often'})
        # An Archipelago YAML keeps it.
        from oot_rando.archipelago.bridge import ap_option_specs
        spec = next(s for s in ap_option_specs() if s['name'] == 'big_poe_count')
        self.assertIn('random', spec['values'])

    def test_vanilla_2nd_reward_is_the_default_and_not_shuffled(self):
        """Ryan 06/12: by default the collector's gold rupee after 10 Big Poes stays as in the game."""
        from oot_rando.logic import rando_options
        defaults = rando_options.validate(rando_options.defaults())
        self.assertEqual(defaults['big_poe_count'], 'vanilla')
        self.assertFalse(rando_options.big_poe_second_shuffled(defaults))
        self.assertEqual(rando_options.big_poe_counts(defaults, 'k'), (5, 10))
        drawn = rando_options.with_big_poe_counts(defaults, 'k')
        # Still vanilla once drawn (Archipelago prepares the world from drawn options);
        # the logic asks for its 10.
        self.assertEqual(drawn['big_poe_count'], 'vanilla')
        self.assertFalse(rando_options.big_poe_second_shuffled(drawn))
        self.assertEqual(rando_options.ap_settings(drawn, True)['big_poe_count'], 10)
        self.assertEqual(rando_options.recorded(defaults)['big_poe_count'], 'vanilla')
        # Seeds made before stored their count (10: a shuffled reward), so they keep their identity.
        older = rando_options.validate({'big_poe_count': 10})
        self.assertTrue(rando_options.big_poe_second_shuffled(older))
        self.assertEqual(rando_options.recorded(older)['big_poe_count'], 10)
        # The 1st reward stays below it.
        with self.assertRaises(ValueError):
            rando_options.validate({'big_poe_first_count': 10, 'big_poe_count': 'vanilla'})
        self.assertTrue(rando_options.BY_NAME['big_poe_count'].supported('vanilla'))
        from oot_rando.archipelago.bridge import ap_option_specs
        spec = next(s for s in ap_option_specs() if s['name'] == 'big_poe_count')
        self.assertIn('vanilla', spec['values'])

    def test_the_collector_gives_two_rewards(self):
        from oot_rando.game.extra_sources import NPC_GIFTS
        poes = [gift for gift in NPC_GIFTS if gift[2] == big_poes.FLOW]
        self.assertEqual([gift[3] for gift in poes], [(('Event329', 'Item_Bottle'),), (('Event330', 'Obj_Rupee_Gold'),)])
        self.assertEqual(poes[0][1], ('Souls|Market Big Poes 1st Reward',))
        self.assertEqual(poes[1][0], ('Market 10 Big Poes',))

    def test_the_shuffled_2nd_reward_is_guarded_once(self):
        from oot_rando.patching import story_fixes
        keys = lambda gifts: {key for _, key, _ in story_fixes.flow_fixes('all', gifts)}
        self.assertNotIn('big_poe_reward_once', keys({}))
        fixes = {key: (path, fix) for path, key, fix in story_fixes.flow_fixes(
            'all', {'big_poes': {'actor': 'Item_Heart', 'flag': 'RandoCheck.x.npc#Market 10 Big Poes'}})}
        self.assertEqual(fixes['big_poe_reward_once'][0], big_poes.PATH)
        self.assertEqual(fixes['big_poe_reward_once'][1].keywords, {'flag': 'RandoCheck.x.npc#Market 10 Big Poes'})


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class WithGame(unittest.TestCase):
    def test_patch(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.extra_sources import event_paths
        from oot_rando.game.world_maps import effective_members
        nup = Nup(NUP)
        try:
            d, m = dictionaries(nup), effective_members(nup)
            paths = event_paths(m, big_poes.FLOW)
            self.assertTrue(paths)
            for path in paths:
                raw = decompress(nup.read(m[path]), d)
                self.assertIs(big_poes.patch_flow(raw, 10), raw)
                events = {e.name: e for e in parse_flow(big_poes.patch_flow(raw, 4, 3)).flowchart.events}
                self.assertEqual(events['Event70'].data.params.data['Value'], 300)
                for name in big_poes.FIRST_EVENTS:
                    self.assertEqual(events[name].data.params.data['Value'], 200)
                guarded, report = big_poes.reward_once(raw, 'RandoCheck.test')
                events = {e.name: e for e in parse_flow(guarded).flowchart.events}
                guard = events[big_poes.REWARD_JOIN].data.nxt.v
                self.assertEqual(guard.name, 'RandoBigPoeRewardCollected')
                self.assertEqual(guard.data.params.data['GameDataName'], 'RandoCheck.test')
                self.assertEqual(guard.data.cases[0].v.name, big_poes.REWARD_SKIP)    # collected: nothing more
                self.assertEqual(guard.data.cases[1].v.name, big_poes.REWARD_TALK)    # first time: the reward
                # Both patches together, in the generator's order.
                both = big_poes.patch_flow(big_poes.reward_once(raw, 'RandoCheck.test')[0], 4, 3)
                self.assertIn('RandoBigPoeRewardCollected', {e.name for e in parse_flow(both).flowchart.events})
        finally:
            nup.stream.close()


if __name__ == '__main__':
    unittest.main()
