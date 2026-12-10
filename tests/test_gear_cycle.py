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
        if name == 'SeqQueryGetNonStructGameDataStruct':
            return found['GameDataFullName']['Default Value']
        if name == 'SeqQueryGetGameDataStruct':
            parent = self.query(found['ParentStruct']['Node Index'], 0)
            return f"{parent}.{found['GameDataName']['Default Value']}"
        if name == 'SeqQueryGetGameDataInt':
            parent = self.query(found['ParentStruct']['Node Index'], 0)
            return int(self.data.get(f"{parent}.{found['GameDataName']['Default Value']}", 0))
        if name == 'SeqQueryGetGameDataEnum':
            parent = self.query(found['ParentStruct']['Node Index'], 0)
            val = self.data.get(f"{parent}.{found['GameDataName']['Default Value']}", 'Empty')
            return val if isinstance(val, int) else murmur3(val)
        if name == 'SeqQueryIsEqualU32':
            return self.hash(found['ValueA']['Node Index']) == self.hash(found['ValueB']['Node Index'])
        if name == 'Element_ModuleIF_Input_Bool':
            return False
        if name == 'SeqQueryIsOpenableShortCut':
            return True
        raise AssertionError('query not modelled: ' + name)

    def hash(self, index):
        node = self.nodes[index]
        if node['Name'] == 'SeqQueryGetGameDataEnum':
            return self.query(index, 0)
        text = inputs(node)['String']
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
        if kind == 'Element_S32Selector':
            source = node['Parameters']['Inputs']['Int'][0]
            value = self.query(source['Node Index'], source['Output Index'])
            for plug in children:
                if not plug.get('Is Default') and plug['Condition'] == value:
                    return self.run(plug['Node Index'])
            return self.run(next(p['Node Index'] for p in children if p.get('Is Default')))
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
        elif node['Name'] == 'SeqOneShotSetGameDataEnum':
            parent = self.query(found['ParentStruct']['Node Index'], 0)
            key = f"{parent}.{found['GameDataName']['Default Value']}"
            val_node = self.nodes[found['Value']['Node Index']]
            val_str = inputs(val_node)['String']['Default Value']
            self.data[key] = val_str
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

    def trade_taps(self, model, count=2, gap=6, after=30):
        """``count`` taps of D-pad Right: the assigned trade item written at each step."""
        steps = []

        def frame():
            model.frame(self.root)
            if 'SeqOneShotSetGameDataEnum' in model.log:
                self.assertIn('SeqSyncPlayerEquipmentAndGameData', model.log)
                self.assertIn('SeqOneShotPouchTargetSyncEquipmentIndex', model.log)
                key = g.ASSIGN_CHILD if model.data.get(g.AGE, False) else g.ASSIGN_ADULT
                steps.append(model.data.get(key))

        for index in range(count):
            model.trig, model.hold = {g.RIGHT}, {g.RIGHT}
            frame()
            model.trig = set()
            for _ in range(2):
                frame()
            model.hold = set()
            for _ in range(gap if index < count - 1 else after):
                frame()
        return steps

    def test_child_trade_double_tap_cycles_held_items_only(self):
        model = Model(self.nodes, {
            g.AGE: True,
            'PouchData.Item_AlarmCucco.StockNum': 1,
            'PouchData.Item_WeirdEgg.StockNum': 0,
            'PouchData.Item_ZeldaLetter.StockNum': 1,
            'PouchData.Item_ClaimCheck.StockNum': 1,  # adult item ignored as child
            g.ASSIGN_CHILD: 'Bomb',
        })
        # Non-trade item currently equipped -> quick-equips first held child trade item (AlarmCucco).
        self.assertEqual(self.trade_taps(model), ['AlarmCucco'])
        # Next double-tap skips unheld WeirdEgg and picks ZeldaLetter.
        self.assertEqual(self.trade_taps(model), ['ZeldaLetter'])
        # Wraps back to AlarmCucco.
        self.assertEqual(self.trade_taps(model), ['AlarmCucco'])
        # Consuming AlarmCucco (StockNum -> 0) leaves only ZeldaLetter.
        model.data['PouchData.Item_AlarmCucco.StockNum'] = 0
        self.assertEqual(self.trade_taps(model), ['ZeldaLetter'])
        # Already on the only held trade item -> no-op.
        self.assertEqual(self.trade_taps(model), [])
        self.assertEqual(model.data[g.ASSIGN_CHILD], 'ZeldaLetter')
        self.assertEqual(model.counter, 0.0)

    def test_adult_trade_double_tap_cycles_held_items_and_skips_unheld(self):
        model = Model(self.nodes, {
            g.AGE: False,
            'PouchData.Item_PocketEgg.StockNum': 1,
            'PouchData.Item_CojiroCucco.StockNum': 1,
            'PouchData.Item_ClaimCheck.StockNum': 1,
            'PouchData.Item_ZeldaLetter.StockNum': 1,  # child item ignored as adult
            g.ASSIGN_ADULT: 'Empty',
        })
        self.assertEqual(self.trade_taps(model), ['PocketEgg'])
        self.assertEqual(self.trade_taps(model), ['CojiroCucco'])
        self.assertEqual(self.trade_taps(model), ['ClaimCheck'])
        self.assertEqual(self.trade_taps(model), ['PocketEgg'])
        self.assertEqual(model.counter, 0.0)

    def test_trade_single_tap_hold_slow_taps_and_mixed_directions_do_not_fire(self):
        model = Model(self.nodes, {
            g.AGE: True,
            'PouchData.Item_AlarmCucco.StockNum': 1,
            'PouchData.Item_ZeldaLetter.StockNum': 1,
            g.ASSIGN_CHILD: 'ZeldaLetter',
        })
        self.assertEqual(self.trade_taps(model, count=1), [])
        self.assertEqual(self.trade_taps(model, gap=40), [])
        model.trig, model.hold = {g.RIGHT}, {g.RIGHT}
        for _ in range(120):
            model.frame(self.root)
            model.trig = set()
            self.assertNotIn('SeqOneShotSetGameDataEnum', model.log)
        self.taps(model, g.UP, count=1, after=4)
        self.assertEqual(self.trade_taps(model, count=1), [])
        self.assertEqual(model.data[g.ASSIGN_CHILD], 'ZeldaLetter')

    def test_trade_nothing_held_writes_nothing(self):
        for age, key in ((True, g.ASSIGN_CHILD), (False, g.ASSIGN_ADULT)):
            model = Model(self.nodes, {g.AGE: age, key: 'Bomb'})
            self.assertEqual(self.trade_taps(model), [])
            self.assertEqual(model.data[key], 'Bomb')

    def test_right_count_stays_out_of_item_menu_range(self):
        model = Model(self.nodes, {
            g.AGE: True,
            'PouchData.Item_AlarmCucco.StockNum': 1,
            'PouchData.Item_ZeldaLetter.StockNum': 1,
            g.ASSIGN_CHILD: 'ZeldaLetter',
        })
        for gap in (2, 6, 12, 30):
            model.trig, model.hold = {g.RIGHT}, {g.RIGHT}
            for frame in range(200):
                if frame == gap:
                    model.trig = {g.RIGHT}
                model.frame(self.root)
                model.trig = set()
                self.assertLess(model.counter, 1.0)

    def test_patched_twice_is_refused(self):
        with self.assertRaises(ValueError):
            g.patch_counter(self.patched)

    def test_mals_inventory_and_controller_double_tap_hints(self):
        from game_fixture import _open
        from oot_rando.formats import msbt
        from oot_rando.formats.inspect_resources import decompress, sarc

        nup, dic, members = _open()
        try:
            raw = decompress(nup.read(members['Mals/USen.Product.110.sarc.zs']), dic)
        finally:
            nup.stream.close()

        patched = g.patch_mals_archive(raw, 'USen')
        # Idempotent
        self.assertEqual(g.patch_mals_archive(patched, 'USen'), patched)

        files = dict(sarc(patched))
        pouch = msbt.load(files[g.POUCH_MSBT])
        for actor in g.TRADE_CAPTION_ACTORS:
            cap = pouch.get(f'{actor}_Caption')
            self.assertIn(b'Double-tap [D-Pad Right] to cycle held trade items.', cap)
            self.assertNotIn(b'\xee\x81', cap)
        for actor in g.HEAD_CAPTION_ACTORS:
            cap = pouch.get(f'{actor}_Caption')
            self.assertIn(b'Double-tap [D-Pad Up] to cycle masks & Goggles of Truth.', cap)
            self.assertNotIn(b'\xee\x81', cap)
        for actor in g.BOOT_CAPTION_ACTORS:
            cap = pouch.get(f'{actor}_Caption')
            self.assertIn(b'Double-tap [D-Pad Down] to swap Iron & Hover Boots.', cap)
            self.assertNotIn(b'\xee\x81', cap)

        menu = msbt.load(files[g.PLUS_MENU_MSBT])
        self.assertIn(b'2x Cycle Trade', menu.get('Pa_System_00-Pa_SystemController_00-Pa_BtnRight_00-T_GuideL_00'))
        self.assertIn(b'2x Cycle Accessory', menu.get('Pa_System_00-Pa_SystemController_00-Pa_BtnUp_00-T_GuideL_00'))
        self.assertIn(b'2x Swap Boots', menu.get('Pa_System_00-Pa_SystemController_00-Pa_BtnDown_00-T_GuideL_00'))
        self.assertIn(b'Double-tap [D-Pad Right]', menu.get('FinishUsedSwordBigGoronChallenge'))
        self.assertNotIn(b'\xee\x81', menu.get('FinishUsedSwordBigGoronChallenge'))

        guide = msbt.load(files[g.ACTION_GUIDE_MSBT])
        self.assertIn(b'Double-tap to cycle trade items.', guide.get('Msg_Navi'))
        self.assertIn(b'Double-tap to cycle.', guide.get('Msg_HeadShortcut'))
        self.assertIn(b'Double-tap to cycle.', guide.get('Msg_BootShortcut'))


if __name__ == '__main__':
    unittest.main()
