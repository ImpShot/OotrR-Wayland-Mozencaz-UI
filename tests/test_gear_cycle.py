"""Quick gear switching (patching/gear_cycle.py): the D-pad branches of the item button counter.
NUP tests need OOT_NUP; they run the patched graph frame by frame on a small model of its nodes."""
import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest

from oot_rando.catalog.hashing import murmur3
from oot_rando.patching import gear_cycle as g

NUP = os.environ.get('OOT_NUP')


def inputs(node):
    return {v['Name']: v for values in node['Parameters']['Inputs'].values() for v in values}


class Model:
    """Runs the counter graph: selectors, F32 selector, simultaneous, and the few actions and
    queries it uses, over a dictionary of game data."""

    def __init__(self, nodes, data):
        self.nodes, self.data, self.counter = nodes, dict(data), 0.0
        self.hold, self.trig, self.log = set(), set(), []

    def query(self, index, output):
        node = self.nodes[index]
        name = node['Name'] or node['Node Type']
        found = inputs(node)
        if name == 'SeqQueryControllerHoldMaskChecker':
            return output in self.hold
        if name == 'SeqQueryControllerTrigMaskChecker':
            return output in self.trig
        if name == 'SeqQueryGetNonStructGameDataBool':
            return self.data.get(found['GameDataFullName']['Default Value'], False)
        if name == 'SeqQueryIsEqualU32':
            return self.hash(found['ValueA']['Node Index']) == self.hash(found['ValueB']['Node Index'])
        if name == 'Element_ModuleIF_Input_Bool':
            return False
        if name == 'SeqQueryIsOpenableShortCut':
            return True
        raise AssertionError('query not modelled: ' + name)

    def hash(self, index):
        text = inputs(self.nodes[index])['String']
        if text['Node Index'] == -1:
            return murmur3(text['Default Value'])
        source = inputs(self.nodes[text['Node Index']])['GameDataFullName']['Default Value']
        return murmur3(self.data.get(source, ''))

    def run(self, index):
        node = self.nodes[index]
        kind = node['Node Type']
        children = node['Plugs'].get('Child', [])
        if kind == 'Element_BoolSelector':
            source = node['Parameters']['Inputs']['Bool'][0]
            value = self.query(source['Node Index'], source['Output Index'])
            return self.run(next(p['Node Index'] for p in children if p['Name'] == ('True' if value else 'False')))
        if kind == 'Element_Simultaneous':
            for plug in children:
                self.run(plug['Node Index'])
            return None
        if kind == 'Element_F32Selector':
            for plug in children:
                if not plug.get('Is Default') and plug['Condition Min'] <= self.counter < plug['Condition Max']:
                    return self.run(plug['Node Index'])
            return self.run(next(p['Node Index'] for p in children if p.get('Is Default')))
        found = inputs(node)
        if node['Name'] == 'SeqOneShotSetNonStructGameDataString64':
            self.data[found['GameDataFullName']['Default Value']] = found['Value']['Default Value']
        elif node['Name'] == 'SeqOneShotSetNonStructGameDataFloat' and found['GameDataFullName']['Default Value'] == g.COUNTER:
            self.counter = found['Value']['Default Value']
        elif node['Name'] == 'SeqOneShotSetNonStructGameDataBool':
            self.data[found['GameDataFullName']['Default Value']] = found['Value']['Default Value']
        elif node['Name'] == 'SeqExecuteAddNonStructGameDataFloat':
            self.counter += 1.0
        self.log.append(node['Name'])
        return None

    def frame(self, root):
        self.log = []
        self.run(root)


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class GearCycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ainb
        from game_fixture import _open
        nup, dic, members = _open()
        try:
            cls.raw = nup.read(members[g.COUNTER_MODULE])
        finally:
            nup.stream.close()
        cls.patched = g.patch_counter(cls.raw)
        document = ainb.AINB.from_binary(cls.patched).as_dict()
        cls.nodes = document['Nodes']
        cls.root = document['Commands'][0]['Root Node Index']

    def taps(self, model, button, count=2, gap=6, after=30):
        """``count`` taps of ``button``, ``gap`` frames apart: the gear written at each step."""
        steps = []

        def frame():
            model.frame(self.root)
            if 'SeqSyncPlayerEquipmentAndGameData' in model.log:
                steps.append((model.data.get(g.EQUIP_HEAD), model.data.get(g.EQUIP_BOOT)))
        for index in range(count):
            model.trig, model.hold = {button}, {button}
            frame()
            model.trig = set()
            for _ in range(2):                     # a short press
                frame()
            model.hold = set()
            for _ in range(gap if index < count - 1 else after):
                frame()
        return steps

    def test_child_masks_double_tap_steps_once(self):
        owned = {'IsGet.Armor_Child_Mask_Keaton': True, 'IsGet.Armor_Child_Mask_Bunny': True,
                 g.LENS: True, g.AGE: True}
        model = Model(self.nodes, dict(owned, **{g.EQUIP_HEAD: 'Armor_Child_Mask_Bunny'}))
        self.assertEqual([h for h, _ in self.taps(model, g.UP)], ['Armor_Child_GlassTruth'])
        self.assertEqual([h for h, _ in self.taps(model, g.UP)], ['Armor_Child_Mask_Keaton'])
        self.assertEqual(model.counter, 0.0)

    def test_lens_by_its_pouch_name_counts_as_the_lens(self):
        model = Model(self.nodes, {'IsGet.Armor_Child_Mask_Skull': True, g.LENS: True, g.AGE: True,
                                   g.EQUIP_HEAD: 'Armor_GlassTruth'})
        self.assertEqual([h for h, _ in self.taps(model, g.UP)], ['Armor_Child_Mask_Skull'])

    def test_adult_head_is_the_lens_only(self):
        model = Model(self.nodes, {'IsGet.Armor_Child_Mask_Keaton': True, g.LENS: True, g.AGE: False,
                                   g.EQUIP_HEAD: ''})
        self.assertEqual([h for h, _ in self.taps(model, g.UP)], ['Armor_Adult_GlassTruth'])

    def test_adult_boots_swap_on_double_tap(self):
        model = Model(self.nodes, {'IsGet.Armor_Adult_HeavyBoot': True, 'IsGet.Armor_Adult_HoverBoot': True,
                                   g.AGE: False, g.EQUIP_BOOT: 'Armor_Adult_HeavyBoot'})
        self.assertEqual([b for _, b in self.taps(model, g.DOWN)], ['Armor_Adult_HoverBoot'])
        self.assertEqual([b for _, b in self.taps(model, g.DOWN)], ['Armor_Adult_HeavyBoot'])
        model.data[g.EQUIP_BOOT] = ''
        self.assertEqual([b for _, b in self.taps(model, g.DOWN)], ['Armor_Adult_HeavyBoot'])

    def test_boots_swap_the_frame_after_the_second_press(self):
        model = Model(self.nodes, {'IsGet.Armor_Adult_HeavyBoot': True, 'IsGet.Armor_Adult_HoverBoot': True,
                                   g.AGE: False, g.EQUIP_BOOT: 'Armor_Adult_HeavyBoot'})
        model.trig = {g.DOWN}
        model.frame(self.root)
        model.trig = set()
        for _ in range(4):
            model.frame(self.root)
        model.trig = {g.DOWN}
        model.frame(self.root)                             # second press
        model.trig = set()
        model.data[g.ACTIVE_BOOT] = False                  # the game's first tap took them off
        model.frame(self.root)                             # the next frame: swapped, and worn
        self.assertEqual(model.data[g.EQUIP_BOOT], 'Armor_Adult_HoverBoot')
        self.assertIs(model.data[g.ACTIVE_BOOT], True)

    def test_child_never_gets_boots(self):
        model = Model(self.nodes, {'IsGet.Armor_Adult_HeavyBoot': True, g.AGE: True, g.EQUIP_BOOT: ''})
        self.assertEqual(self.taps(model, g.DOWN), [])

    def test_single_tap_and_hold_leave_the_game_alone(self):
        model = Model(self.nodes, {'IsGet.Armor_Adult_HeavyBoot': True, 'IsGet.Armor_Adult_HoverBoot': True,
                                   g.AGE: False, g.EQUIP_BOOT: 'Armor_Adult_HeavyBoot'})
        self.assertEqual(self.taps(model, g.DOWN, count=1), [])
        model.trig, model.hold = {g.DOWN}, {g.DOWN}           # held for two seconds
        for _ in range(120):
            model.frame(self.root)
            model.trig = set()
            self.assertNotIn('SeqSyncPlayerEquipmentAndGameData', model.log)
        self.assertEqual(model.data[g.EQUIP_BOOT], 'Armor_Adult_HeavyBoot')

    def test_slow_taps_are_two_single_taps(self):
        model = Model(self.nodes, {'IsGet.Armor_Adult_HeavyBoot': True, 'IsGet.Armor_Adult_HoverBoot': True,
                                   g.AGE: False, g.EQUIP_BOOT: 'Armor_Adult_HeavyBoot'})
        self.assertEqual(self.taps(model, g.DOWN, gap=40), [])

    def test_up_then_down_is_no_double_tap(self):
        model = Model(self.nodes, {'IsGet.Armor_Adult_HeavyBoot': True, 'IsGet.Armor_Adult_HoverBoot': True,
                                   g.LENS: True, g.AGE: False, g.EQUIP_BOOT: 'Armor_Adult_HeavyBoot'})
        self.taps(model, g.UP, count=1, after=4)
        self.assertEqual(self.taps(model, g.DOWN, count=1), [])

    def test_nothing_owned_writes_nothing(self):
        for age in (True, False):
            model = Model(self.nodes, {g.AGE: age, g.EQUIP_HEAD: ''})
            self.assertEqual(self.taps(model, g.UP), [])

    def test_count_stays_out_of_the_item_menu_range(self):
        model = Model(self.nodes, {'IsGet.Armor_Child_Mask_Keaton': True, g.AGE: True})
        for gap in (2, 6, 12, 30):
            model.trig, model.hold = {g.UP}, {g.UP}
            for frame in range(200):
                if frame == gap:
                    model.trig = {g.UP}
                model.frame(self.root)
                model.trig = set()
                self.assertLess(model.counter, 1.0)

    def test_patched_twice_is_refused(self):
        with self.assertRaises(ValueError):
            g.patch_counter(self.patched)


if __name__ == '__main__':
    unittest.main()
