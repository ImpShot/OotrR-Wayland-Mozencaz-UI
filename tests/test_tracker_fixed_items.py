"""The tracker gives the logic the items that never move (shops, drops, Time Travel), as the N64
randomizer does, so checks behind a bought shield or adult Link are no longer "logic unknown"."""
import _src_path  # noqa: F401  (src on sys.path)
from collections import Counter
import unittest

from oot_rando.logic import rando_options
from oot_rando.logic.world import World
from oot_rando.randomizer.full_randomizer import prepare
from oot_rando.tracker.auto_tracker import TrackerSession


class FixedItemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = World()
        cls.logic = prepare(cls.data, rando_options.defaults(), {}, [], 'fixed', True).logic
        cls.fixed = TrackerSession.fixed_items(cls.data, cls.logic)

    def sweep(self, placements, counts):
        return self.logic.sweep(placements, self.logic.new_state(Counter(counts)))[1]

    def test_what_is_fixed(self):
        self.assertEqual(self.fixed['Master Sword Pedestal'], 'Time Travel')
        self.assertEqual(self.fixed['Deliver Rutos Letter'], 'Deliver Letter')
        self.assertIn('Buy Deku Shield', self.fixed.values())
        self.assertTrue(any(item.endswith('Drop') for item in self.fixed.values()))
        types = {self.data.location_type(name) for name in self.fixed} - {None}
        self.assertLessEqual(types, {'Shop', 'Drop', 'Event', 'NPC'})   # NPC: the bean salesman only
        self.assertEqual({n for n in self.fixed if self.data.location_type(n) == 'NPC'}, {'ZR Magic Bean Salesman'})

    def test_a_shuffled_location_is_left_alone(self):
        shop = next(name for name, item in self.fixed.items() if item == 'Buy Deku Shield')
        saved = self.logic.virtual
        try:
            self.logic.virtual = {'Remake|test': [shop]}
            self.assertNotIn(shop, TrackerSession.fixed_items(self.data, self.logic))
        finally:
            self.logic.virtual = saved

    def test_the_deku_tree_and_adult_link(self):
        empty = {name: None for name in self.logic.location_names()}
        filled = dict(empty, **self.fixed)
        self.assertNotIn('Deku Tree Slingshot Chest', self.sweep(empty, {'Kokiri Sword': 1}))
        self.assertIn('Deku Tree Slingshot Chest', self.sweep(filled, {'Kokiri Sword': 1}))


    def test_bean_salesman(self):
        """Beans come from the salesman: reached as child, a bean spot is in logic; never assumed."""
        self.assertEqual(self.fixed['ZR Magic Bean Salesman'], 'Buy Magic Bean')
        earned = TrackerSession.earned_items(self.data, self.fixed)
        self.assertLessEqual(set(TrackerSession.UNPLACED_BEANS) | {'Buy Magic Bean'}, earned)

    def test_randomizer_logic_beans(self):
        """The seed's own logic agrees: the only beans are the salesman's, bought as child."""
        context = prepare(self.data, rando_options.defaults(), {}, [], 'beans', True)
        beans = {location: item for location, item in context.base.items() if item and 'Bean' in item}
        self.assertEqual(beans, {'ZR Magic Bean Salesman': 'Buy Magic Bean'})
        self.assertFalse([item for item in context.pool if 'Bean' in str(item)])

class EarnedTests(unittest.TestCase):
    def test_story_events_are_earned_not_assumed(self):
        data = World()
        logic = prepare(data, rando_options.defaults(), {}, [], 'earned', True).logic
        fixed = TrackerSession.fixed_items(data, logic)
        earned = TrackerSession.earned_items(data, fixed)
        self.assertIn('Showed Mido Sword & Shield', earned)
        self.assertIn('Time Travel', earned)
        self.assertNotIn('Kokiri Sword', earned)
        places = dict({name: None for name in logic.location_names()}, **fixed)
        # A new game, with every unreadable item assumed but the events earned: no Kokiri Sword,
        # so Mido is never shown and the slingshot room is out of reach.
        hopeful = Counter({item: 99 for item in logic.referenced - earned - {'Kokiri Sword'}})
        found = logic.sweep(places, logic.new_state(hopeful))[1]
        self.assertNotIn('Deku Tree Slingshot Chest', found)
