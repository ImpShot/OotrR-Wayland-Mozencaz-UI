"""Frozen seed identities (no game needed).

``settings_identity`` hashes ``Settings.to_dict()``: the seed id of every installed seed,
party and Archipelago slot depends on its exact shape (omitted defaults, legacy names,
sorted lists). A refactor of ``Settings`` or ``rando_options`` must keep these values.

If one changes on purpose (a new option recorded in every seed, a preset changed), bump
``GENERATOR_VERSION`` in randomizer_core.py and update the value here in the same commit.
"""
import _src_path  # noqa: F401
import unittest

from oot_rando.logic import rando_options
from oot_rando.randomizer.randomizer_core import Settings, settings_identity

EXPECTED = {
    'prudent_default': 'a280da56243598d2469066cba429ca2a95b01e61a30e25257be7ba28d3191787',
    'no_chests': 'bbd0ec1f72cc2708fb351baef03e79c6be9b6e1d09805bf8a553584bfbbe9cff',
    'skips': '0275deda9945d927524541c6168306b8cdba519f9b600ae149966f679fc6bbea',
    'legacy_skip_intro': '2ef2d6c2eddc8f97631e186127694c7e3c33f8d7c583615093d22ca54aed69dd',
    'full_ap_defaults': '6292b30811b95b4d87f2fed317e5dfcf2215867c35cc7626a6177fc717cb042b',
    'full_everything': '9583984067bbf59f88c087f16241ec7726478a29a9d2d05bb485f993eb336ee7',
    'full_prudent': '0b702fe296ef644359dfd59f4c1ca532ec08309dfbfe4169ae9e2111ce6c9398',
}


def cases():
    found = {
        'prudent_default': Settings('identity'),
        'no_chests': Settings('identity', randomize_chests=False),
        'skips': Settings('identity', skip_locked_cutscenes=True, skip_chest_cutscenes=True,
                          skulltulas_always_present=True),
        'legacy_skip_intro': Settings.from_dict({'seed': 'identity', 'skip_intro': True}),
    }
    for preset in ('ap_defaults', 'everything', 'prudent'):
        found['full_' + preset] = Settings('identity', randomize_chests=False, full=rando_options.preset(preset))
    return found


class SeedIdentityTest(unittest.TestCase):
    def test_identities_are_frozen(self):
        for name, settings in cases().items():
            with self.subTest(name):
                # Fixed generator/adapter versions: only the settings serialization is frozen here.
                self.assertEqual(settings_identity(settings, 'frozen', 'frozen'), EXPECTED[name])

    def test_round_trip_keeps_the_identity(self):
        for name, settings in cases().items():
            with self.subTest(name):
                again = Settings.from_dict(settings.to_dict())
                self.assertEqual(settings_identity(again), settings_identity(settings))

    def test_serialization_does_not_change_the_settings(self):
        for name, settings in cases().items():
            with self.subTest(name):
                before = settings.to_dict()
                settings.to_dict()
                settings.validate()
                self.assertEqual(settings.to_dict(), before)

    def test_read_artifact_accepts_earlier_patch_revision_with_retired_options(self):
        import hashlib
        import json
        import tempfile
        from pathlib import Path
        from oot_rando.patching.randomize_kokiri import BUILD, TITLE
        from oot_rando.randomizer.artifact import read_artifact
        from oot_rando.randomizer.randomizer_core import ADAPTER_VERSION, GENERATOR_VERSION

        full_opts = dict(rando_options.recorded(rando_options.defaults()))
        full_opts.update({
            'chest_matching': 'strict',
            'progressive_order': True,
            'progressive_strict': False,
            'spiritual_stones': 'door',
        })
        raw_settings = {
            'seed': 'beta logic',
            'randomize_chests': False,
            'pool': ['TBox_Rupee_Green'],
            'excluded_checks': [],
            'avoid_vanilla': True,
            'open_forest': True,
            'categories': {},
            'full': dict(sorted(full_opts.items())),
        }
        seed_id = hashlib.sha256(
            json.dumps(
                {'generator': GENERATOR_VERSION, 'adapter': ADAPTER_VERSION, 'settings': raw_settings},
                ensure_ascii=False,
                sort_keys=True,
                separators=(',', ':'),
            ).encode('utf-8')
        ).hexdigest()
        dummy = b'dummy-romfs-bytes'
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / 'romfs').mkdir()
            (sdir / 'romfs' / 'dummy.bin').write_bytes(dummy)
            manifest = {
                'schema_version': 1,
                'title_id': TITLE,
                'build_id': BUILD,
                'generator_version': GENERATOR_VERSION,
                'adapter_version': ADAPTER_VERSION,
                'patch_revision': 11,
                'seed_id': seed_id,
                'settings': raw_settings,
                'files': {'dummy.bin': {'size': len(dummy), 'sha256': hashlib.sha256(dummy).hexdigest()}},
            }
            (sdir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            (sdir / 'checks.json').write_text(
                json.dumps({'seed_id': seed_id, 'checks': [{'id': 'c1', 'name': 'Test', 'region': 'Kokiri Forest'}]}),
                encoding='utf-8',
            )
            mf, cat = read_artifact(sdir)
            self.assertEqual(mf['seed_id'], seed_id)
            self.assertEqual(len(cat['checks']), 1)

            manifest['seed_id'] = '0' * 64
            (sdir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Seed identity does not match'):
                read_artifact(sdir)


if __name__ == '__main__':
    unittest.main()
