"""Freestanding pieces of heart: their own switch, apart from the freestanding rupees and hearts."""
import _src_path  # noqa: F401
import unittest

from oot_rando.logic import rando_options
from oot_rando.randomizer.full_randomizer import enabled_sources, source_in_scope
from oot_rando.randomizer.randomizer_core import Settings, settings_identity

PIECE = {'source': 'freestanding', 'vanilla': 'Piece of Heart', 'folder': 'Kakariko'}
DUNGEON_PIECE = {'source': 'freestanding', 'vanilla': 'Piece of Heart', 'folder': 'IceCavern'}
RUPEE = {'source': 'freestanding', 'vanilla': 'Rupee (20)', 'folder': 'Kakariko'}


def options(**changes):
    return dict(rando_options.defaults(), **changes)


class Switch(unittest.TestCase):
    def test_pieces_apart_from_rupees(self):
        sources = enabled_sources(options(shuffle_freestanding_items='off', shuffle_freestanding_hearts=True))
        self.assertTrue(source_in_scope(PIECE, sources))
        self.assertTrue(source_in_scope(DUNGEON_PIECE, sources))   # anywhere
        self.assertFalse(source_in_scope(RUPEE, sources))
        sources = enabled_sources(options(shuffle_freestanding_items='all', shuffle_freestanding_hearts=False))
        self.assertFalse(source_in_scope(PIECE, sources))
        self.assertTrue(source_in_scope(RUPEE, sources))

    def test_on_by_default(self):
        self.assertIs(rando_options.defaults()['shuffle_freestanding_hearts'], True)
        self.assertTrue(source_in_scope(PIECE, enabled_sources(rando_options.defaults())))

    def test_grouped_with_the_chests(self):
        values = rando_options.set_category(rando_options.defaults(), 'world_chests', False)
        self.assertEqual((values['shuffle_chests'], values['shuffle_boss_hearts'],
                          values['shuffle_freestanding_hearts']), (False, False, False))
        values = rando_options.set_category(values, 'world_chests', True)
        self.assertEqual((values['shuffle_chests'], values['shuffle_boss_hearts'],
                          values['shuffle_freestanding_hearts']), (True, True, True))


class OlderSettings(unittest.TestCase):
    def test_missing_option_follows_the_freestanding_items(self):
        for loose, pieces in (('off', False), ('dungeons', True), ('overworld', True), ('all', True)):
            with self.subTest(loose):
                stored = rando_options.recorded(options(shuffle_freestanding_items=loose))
                stored.pop('shuffle_freestanding_hearts', None)
                self.assertIs(rando_options.validate(stored)['shuffle_freestanding_hearts'], pieces)
                self.assertIs(rando_options.freestanding_hearts_shuffled(stored), pieces)

    def test_matching_value_not_recorded(self):
        stored = rando_options.recorded(options(shuffle_freestanding_items='all'))
        self.assertNotIn('shuffle_freestanding_hearts', stored)
        stored = rando_options.recorded(options(shuffle_freestanding_items='off'))
        self.assertIs(stored['shuffle_freestanding_hearts'], True)

    def test_old_seed_identity_kept(self):
        # A seed made before the switch (freestanding items on): same identity as the new
        # settings that mean the same (pieces shuffled with the rupees).
        old = {k: v for k, v in rando_options.recorded(options(shuffle_freestanding_items='all')).items()
               if k != 'shuffle_freestanding_hearts'}
        new = options(shuffle_freestanding_items='all', shuffle_freestanding_hearts=True)
        a = Settings('identity', randomize_chests=False, full=rando_options.validate(old))
        b = Settings('identity', randomize_chests=False, full=new)
        self.assertEqual(settings_identity(a, 'frozen', 'frozen'), settings_identity(b, 'frozen', 'frozen'))


if __name__ == '__main__':
    unittest.main()
