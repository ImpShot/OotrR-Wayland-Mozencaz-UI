"""A Rupee Mania seed built and verified from the game. Needs OOT_NUP."""
import _src_path  # noqa: F401  (src on sys.path)
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

NUP = os.environ.get('OOT_NUP')


def _tamper_one_event(out):
    """Change one text parameter of one produced event flow, manifest kept consistent."""
    from oot_rando.formats.evfl_tools import params_by_event, parse_flow
    from oot_rando.formats.inspect_nup import Nup
    from oot_rando.formats.inspect_resources import decompress, dictionaries
    from oot_rando.patching.event_patch import patch_event_params
    from oot_rando.randomizer.randomizer_core import recompress

    manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
    d = dictionaries(Nup(NUP))
    for name in sorted(manifest['files']):
        if not (name.startswith('Event/EventFlow/') and name.endswith('.bfevfl.zs')):
            continue
        path = out / 'romfs' / name
        data = path.read_bytes()
        raw = decompress(data, d)
        for event, params in sorted(params_by_event(parse_flow(raw)).items()):
            for key, value in sorted((params or {}).items()):
                if isinstance(value, str) and value and key == 'MessageId':
                    changed = recompress(patch_event_params(raw, [(event, key, value, value + 'x')]), data, d)
                    path.write_bytes(changed)
                    manifest['files'][name] = {'size': len(changed), 'sha256': hashlib.sha256(changed).hexdigest()}
                    (out / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                    return name
    raise AssertionError('No produced event flow with a message to change')


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class EconomySeed(unittest.TestCase):
    def test_builds_verifies_and_still_rejects_a_changed_event(self):
        from oot_rando.logic import rando_options
        from oot_rando.randomizer.randomizer_core import Settings, generate
        from oot_rando.randomizer.verify import verify

        settings = Settings('economy-seed', randomize_chests=False, full=rando_options.preset('ap_defaults'),
                            economy_preset='gold_rush')
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'seed'
            manifest = generate(NUP, out, settings)
            edits = manifest['skips']['item_replacements']['edits']
            # Several replacements in one flow: all must be undone before the comparison.
            self.assertTrue(any(len(rows) > 1 for rows in edits['events'].values()))
            self.assertTrue(verify(NUP, out)['beatable'])
            name = _tamper_one_event(out)
            with self.assertRaisesRegex(ValueError, 'Event modified outside the spoiler: ' + name):
                verify(NUP, out)


if __name__ == '__main__':
    unittest.main()
