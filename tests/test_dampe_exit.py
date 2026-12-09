"""Dampé's race: the Song of Time block at the finish (patching/dampe_exit.py). NUP tests need OOT_NUP."""
import _src_path  # noqa: F401  (src on sys.path)
import math
import os
import unittest

from oot_rando.patching import dampe_exit

NUP = os.environ.get('OOT_NUP')


class Block(unittest.TestCase):
    def test_copy_of_a_standalone_block(self):
        template = {'Gyaml': dampe_exit.BLOCK, 'Hash': 5, 'Translate': [1.0, 2.0, 3.0], 'Rotate': [0.0, 0.0, 0.0],
                    'Phive': {'Placement': {'ID': 5}}, 'Bakeable': True, 'Dynamic': {'isDisableAttentionLineCheck': True}}
        actor = dampe_exit.block_actor(template)
        self.assertEqual(int(actor['Hash']), dampe_exit.BLOCK_HASH)
        self.assertEqual(int(actor['Phive']['Placement']['ID']), dampe_exit.BLOCK_HASH)
        self.assertEqual(actor['Translate'], [dampe_exit.f32(v) for v in dampe_exit.POSITION])
        self.assertAlmostEqual(actor['Rotate'][1], math.pi / 2)
        self.assertNotIn('Dynamic', actor)
        self.assertEqual(template['Hash'], 5)   # the template is left as it is

    def test_linked_blocks_are_not_templates(self):
        linked = {'Gyaml': dampe_exit.BLOCK, 'Links': [{'Dst': 1}]}
        alone = {'Gyaml': dampe_exit.BLOCK}
        self.assertEqual(dampe_exit.template_index([linked, {'Gyaml': 'Other'}, alone]), 2)
        with self.assertRaises(ValueError):
            dampe_exit.template_index([linked])


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class InTheGame(unittest.TestCase):
    def test_block_added_to_the_graveyard(self):
        from game_fixture import _open
        from oot_rando.formats import byml_codec
        from oot_rando.formats.inspect_resources import decompress
        nup, dic, members = _open()
        try:
            grave = decompress(nup.read(members[dampe_exit.MAP]), dic)
            template = decompress(nup.read(members[dampe_exit.TEMPLATE_MAP]), dic)
        finally:
            nup.stream.close()
        raw, report = dampe_exit.add_block(grave, template)
        before = byml_codec.load(grave)['root']['Actors']
        after = byml_codec.load(raw)['root']['Actors']
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual((after[-1]['Gyaml'], int(after[-1]['Hash'])), (dampe_exit.BLOCK, dampe_exit.BLOCK_HASH))
        self.assertEqual(report['map'], dampe_exit.MAP)
        # Read back from the saved map, the block is the one built (what verify compares).
        built = dampe_exit.block_actor(byml_codec.load(template)['root']['Actors'][report['template_index']])
        for key in ('Translate', 'Rotate', 'Scale'):
            self.assertEqual(after[-1].get(key), built.get(key), key)
        with self.assertRaises(ValueError):
            dampe_exit.add_block(raw, template)


if __name__ == '__main__':
    unittest.main()
