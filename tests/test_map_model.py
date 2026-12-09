"""The map view's decisions (tracker/map_model.py) and the notes kept with manual ticks."""
import _src_path  # noqa: F401  (src on sys.path)
import json
import tempfile
import unittest
from pathlib import Path

from oot_rando.tracker import map_model as mm
from oot_rando.tracker.manual_tracker import ManualTracker


def row(ident, x, z, category='full_chests', logic='exact', map_name='KokiriForest_Child', region='Kokiri Forest',
        name=None, y=0.0):
    return {'id': ident, 'name': name or ident, 'category': category, 'logic': logic, 'region': region,
            'places': [{'map': map_name, 'area': map_name.split('_')[0], 'age': None, 'x': x, 'y': y, 'z': z}]}


class Statuses(unittest.TestCase):
    def test_one_check(self):
        chest, shop = {'category': 'full_chests'}, {'category': 'full_shop'}
        self.assertEqual(mm.check_status(chest, {'completed': True, 'access': 'blocked'}), 'cleared')
        self.assertEqual(mm.check_status(chest, {'access': 'available'}), 'available')
        self.assertEqual(mm.check_status(chest, {'access': 'blocked'}), 'blocked')
        self.assertEqual(mm.check_status(shop, {'access': 'blocked'}), 'inspectable')
        self.assertEqual(mm.check_status(shop, {'access': 'available'}), 'available')     # in logic: green first
        self.assertEqual(mm.check_status(shop, {'access': 'available'}, inspectable=()), 'available')
        self.assertEqual(mm.check_status(chest, {'access': 'partial'}), 'unknown')
        self.assertEqual(mm.check_status(chest, {}), 'unknown')

    def test_items_in_plain_view(self):
        """Kak Windmill and Graveyard freestanding PoH: green in logic, else blue until noted, then red."""
        for name in ('Graveyard Freestanding PoH', 'Kak Windmill Freestanding PoH (child)'):
            poh = {'category': 'full_freestanding', 'name': name}
            self.assertEqual(mm.check_status(poh, {'access': 'blocked'}), 'inspectable')
            self.assertEqual(mm.check_status(poh, {'access': 'unknown'}), 'inspectable')
            self.assertEqual(mm.check_status(poh, {'access': 'available'}), 'available')
            self.assertEqual(mm.check_status(poh, {'access': 'blocked'}, inspectable=()), 'blocked')   # noted
            self.assertEqual(mm.check_status(poh, {'completed': True}), 'cleared')
        other = {'category': 'full_freestanding', 'name': 'LH Freestanding PoH'}
        self.assertEqual(mm.check_status(other, {'access': 'blocked'}), 'blocked')

    def test_several_checks_at_one_spot(self):
        self.assertEqual(mm.marker_status(['available', 'available']), 'available')
        self.assertEqual(mm.marker_status(['available', 'blocked']), 'partial')
        self.assertEqual(mm.marker_status(['available', 'cleared']), 'available')      # done ones drop out
        self.assertEqual(mm.marker_status(['cleared', 'cleared']), 'cleared')
        self.assertEqual(mm.marker_status(['blocked', 'inspectable']), 'inspectable')
        self.assertEqual(mm.marker_status(['blocked', 'unknown']), 'unknown')
        self.assertEqual(mm.marker_status(['blocked', 'cleared']), 'blocked')

    def test_every_status_has_a_colour_a_shape_and_a_label(self):
        for status in mm.STATUSES:
            self.assertIn(status, mm.COLOURS)
            self.assertIn(status, mm.LABELS)
            self.assertIn(status, mm.SHAPES)
        self.assertEqual(len(set(mm.SHAPES.values())), len(mm.STATUSES))   # colour-blind safe


class Markers(unittest.TestCase):
    def setUp(self):
        self.rows = [
            row('shop1', 10.0, 10.0, 'full_shop', name='Shop item 1'),
            row('shop2', 10.5, 10.2, 'full_shop', name='Shop item 2'),   # same shelf: one marker
            row('chest', 40.0, -5.0),
            row('junk', 20.0, 20.0, logic='junk'),                         # filler only
            row('other_map', 0.0, 0.0, map_name='LostWoods_Child', region='Lost Woods'),
            {'id': 'npc#Saria', 'name': 'Saria', 'category': 'full_npc', 'logic': 'exact'},   # no place
        ]

    def test_grouping_filler_and_notes(self):
        states = {'shop1': {'access': 'available'}, 'shop2': {'access': 'blocked'}, 'chest': {'access': 'blocked'}}
        found = mm.markers(self.rows, states, 'KokiriForest_Child', notes={'shop2': 'Hookshot'})
        self.assertEqual(len(found), 2)                                    # shelf + chest; junk hidden
        shelf = next(m for m in found if len(m.checks) == 2)
        self.assertEqual(shelf.statuses, {'shop1': 'available', 'shop2': 'inspectable'})   # in logic: green; else blue
        self.assertEqual(shelf.status, 'partial')
        self.assertIn('Shop item 2: Inspectable  [Hookshot]', shelf.lines())
        self.assertEqual(shelf.title(), 'Shop')                            # one marker per shop
        picked = mm.markers(self.rows, states, 'KokiriForest_Child', notes={'shop1': 'item:Icon/Weapon_Range_Bow'})
        self.assertEqual(next(m for m in picked if len(m.checks) == 2).statuses['shop1'], 'available')
        with_filler = mm.markers(self.rows, states, 'KokiriForest_Child', show_filler=True)
        self.assertEqual(len(with_filler), 3)
        self.assertEqual(next(m for m in with_filler if m.checks[0].id == 'junk').status, 'unknown')
        self.assertEqual(mm.counts(found), {'available': 1, 'inspectable': 1, 'partial': 1, 'blocked': 1})

    def test_a_shop_shows_its_shuffled_shelves_as_one_marker(self):
        rows = [row(f's{i}', 10.0 + i * 3, 10.0, 'full_shop', name=f'KF Shop Item {i}') for i in (2, 7, 5)]
        found = mm.markers(rows, {}, 'KokiriForest_Child')
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].name, 'KF Shop')
        self.assertEqual([c.name for c in found[0].checks], ['KF Shop Item 2', 'KF Shop Item 5', 'KF Shop Item 7'])
        self.assertEqual(len(mm.markers(rows, {}, 'KokiriForest_Child', radius=-1)), 3)   # pin editor: apart

    def test_map_list(self):
        maps = mm.map_list(self.rows)
        self.assertEqual([m[0] for m in maps], ['KokiriForest_Child', 'LostWoods_Child'])
        self.assertEqual(maps[0], ('KokiriForest_Child', 'Kokiri Forest (child)', 3))
        self.assertEqual(mm.map_list(self.rows, show_filler=True)[0][2], 4)
        self.assertEqual(mm.map_label('Kakariko_Adult_Alternative', 'Kakariko Village'), 'Kakariko Village (adult, alt.)')
        self.assertEqual(mm.map_label('InsideTheDekuTree'), 'Great Deku Tree')
        self.assertEqual(mm.map_label('InsideTheDekuTree', 'Deku Tree'), 'Great Deku Tree')


class Views(unittest.TestCase):
    def test_round_trip_and_zoom_keeps_the_point_under_the_pointer(self):
        found = mm.markers([row('a', -50, -20), row('b', 50, 30)], {}, 'KokiriForest_Child')
        view = mm.View.around(found, 800, 600)
        for x, z in ((-50, -20), (50, 30), (0, 0)):
            px, py = view.to_screen(x, z)
            self.assertTrue(0 <= px <= 800 and 0 <= py <= 600)
            wx, wz = view.to_world(px, py)
            self.assertAlmostEqual(wx, x)
            self.assertAlmostEqual(wz, z)
        before = view.to_world(300, 200)
        view.zoom_at(300, 200, 2.0)
        after = view.to_world(300, 200)
        self.assertAlmostEqual(before[0], after[0])
        self.assertAlmostEqual(before[1], after[1])
        view.zoom_at(0, 0, 1000)
        self.assertEqual(view.zoom, 12.0)                               # clamped

    def test_hit_and_order(self):
        found = mm.markers([row('a', 0, 0), row('b', 30, 0)], {'a': {'access': 'available'}}, 'KokiriForest_Child')
        view = mm.View.around(found, 400, 300)
        px, py = view.to_screen(0, 0)
        self.assertEqual(mm.hit(found, view, px + 3, py - 3, 14).checks[0].id, 'a')
        self.assertIsNone(mm.hit(found, view, px + 60, py + 60, 14))
        self.assertEqual(mm.draw_order(found)[-1].status, 'available')   # actionable on top


class Notes(unittest.TestCase):
    def test_notes_are_saved_with_the_ticks(self):
        with tempfile.TemporaryDirectory() as folder:
            tracker = ManualTracker(folder, 'seed', 'slot', ['a', 'b'])
            tracker.set_note('a', '  Hookshot  ')
            tracker.set_completed('b', True)
            again = ManualTracker(folder, 'seed', 'slot', ['a', 'b'])
            self.assertEqual(again.notes, {'a': 'Hookshot'})
            self.assertEqual(again.completed, {'b'})
            again.set_note('a', '')
            self.assertEqual(ManualTracker(folder, 'seed', 'slot', ['a', 'b']).notes, {})
            data = json.loads(next(Path(folder).glob('*.json')).read_text())
            self.assertNotIn('notes', data)                                # old files stay as they were
            with self.assertRaises(ValueError):
                again.set_note('zzz', 'x')


if __name__ == '__main__':
    unittest.main()


class Images(unittest.TestCase):
    """Area map calibration from the game's own capture data (tracker/map_images.py)."""

    def test_table_from_menu_and_capture(self):
        from oot_rando.tracker import map_images as mi
        menu = {'MapMenuParamArray': [
            {'BancName': ['KokiriForest_Child', 'KokiriForest_Adult'], 'TextureName': ['KokiriForest_Child_00', 'KokiriForest_Adult_00', '']},
            {'BancName': ['KakarikoVillage_Child', 'KakarikoVillage_Adult'], 'ChangeBancInfo': [{'BancName': 'KakarikoVillage_Adult_Alternative'}],
             'TextureName': ['KakarikoVillage_Child_00', 'KakarikoVillage_Adult_00', '']},
            {'BancName': ['InsideTheDekuTree', 'InsideTheDekuTree'], 'TextureName': ['InsideTheDekuTree', 'InsideTheDekuTree', '']}]}
        capture = {'MapCaptureParamArray': [
            {'CameraPos': {'X': -5.0, 'Y': 120.0, 'Z': -12.0}, 'Height': 300.0},
            {'CameraPos': {'X': -50.0, 'Y': 200.0, 'Z': 42.0}, 'Height': 246.0},
            {'CameraPos': {'X': -36.0, 'Y': 200.0, 'Z': 18.0}, 'Height': 125.0, 'IsDungeon': True}]}
        table = mi.table_from(menu, capture)
        self.assertEqual(table['KokiriForest_Child'], {'x': -5.0, 'z': -12.0, 'height': 216.0, 'texture': 'Field/KokiriForest_Child_00'})
        self.assertEqual(table['KakarikoVillage_Adult_Alternative']['texture'], 'Field/KakarikoVillage_Adult_00')
        self.assertNotIn('InsideTheDekuTree', table)                       # no floor textures known
        floors = mi.dungeon_floors([
            '1/romfs/UI/CustomTex/Map/Dungeon/InsideTheDekuTree_1F_State00_Main.bntx.zs',
            '1/romfs/UI/CustomTex/Map/Dungeon/InsideTheDekuTree_B1_State01_Main.bntx.zs',
            '1/romfs/UI/CustomTex/Map/Dungeon/InsideTheDekuTree_B1_State00_Main.bntx.zs',
            '1/romfs/UI/CustomTex/Map/Dungeon/InsideTheDekuTree_1F_Back.bntx.zs',
            '1/romfs/UI/CustomTex/Map/Dungeon/InsideTheDekuTree_All.bntx.zs',
            '0/romfs/UI/CustomTex/Map/Dungeon/InsideTheDekuTree_2F_Main.bntx.zs'])
        self.assertEqual(floors['InsideTheDekuTree'], [
            {'name': 'B1', 'texture': 'Dungeon/InsideTheDekuTree_B1_State00_Main'},
            {'name': '1F', 'texture': 'Dungeon/InsideTheDekuTree_1F_State00_Main'},
            {'name': '2F', 'texture': 'Dungeon/InsideTheDekuTree_2F_Main'}])
        deku = mi.table_from(menu, capture, floors)['InsideTheDekuTree']
        self.assertAlmostEqual(deku['height'], 125.0 * 1440 / 2000)      # a dungeon's Height spans the width
        self.assertEqual([f['name'] for f in deku['floors']], ['B1', '1F', '2F'])

    def test_pixels_and_crops(self):
        from oot_rando.tracker import map_images as mi
        cal = {'x': -5.0, 'z': -12.0, 'height': 300.0, 'texture': 't'}
        rect = mi.world_rect(cal, (1000, 720))                             # cached at half size
        self.assertAlmostEqual(rect[3] - rect[1], 300.0)
        self.assertAlmostEqual((rect[0] + rect[2]) / 2, -5.0)
        box, world = mi.crop_box(cal, (1000, 720), (-5.0, -12.0, 1000.0, 1000.0))   # lower-right quarter
        self.assertEqual(box[:2], (500, 360))
        self.assertEqual(box[2:], (1000, 720))
        self.assertAlmostEqual(world[0], -5.0)
        self.assertEqual(mi.crop_box(cal, (1000, 720), (5000, 5000, 6000, 6000)), (None, None))   # off the map

    def test_no_game_file_means_no_image(self):
        from oot_rando.tracker import map_images as mi
        with tempfile.TemporaryDirectory() as folder:
            images = mi.MapImages(folder, None)
            self.assertIsNone(images.image('KokiriForest_Child'))
            self.assertIn('Settings', images.status)


class Floors(unittest.TestCase):
    """Which floor of a dungeon each check is drawn on (map_model.assign_floors)."""

    def check(self, ident, x, z, y):
        return mm.Check(ident, ident, 'chest', 'exact', 'D', x, z, y)

    def test_shapes_then_height(self):
        lower = lambda x, z: x < 10                     # the lower floor: the west part
        upper = lambda x, z: x > -10                    # the upper floor: the east part
        checks = [self.check('e', -20, 0, 0.0),         # only on the lower floor's shape
                  self.check('a', 20, 0, 30.0),         # only on the upper floor's shape
                  self.check('b', 0, 0, 10.0),          # on both: low, so the lower floor
                  self.check('c', 0, 0, 29.0),          # on both: high, so the upper floor
                  self.check('d', 50, 0, 1.0)]          # on the upper shape only, but ~30 m too low
        floors = mm.assign_floors(checks, [('B1', lower), ('1F', upper)])
        where = {c.id: floors[(c.x, c.z, c.y)] for c in checks}
        self.assertEqual(where['e'], 'B1')
        self.assertEqual(where['a'], '1F')
        self.assertEqual(where['c'], '1F')
        self.assertEqual(where['b'], 'B1')
        self.assertEqual(where['d'], 'B1')              # the height wins over a shape this far off

    def test_no_shapes_split_by_height(self):
        checks = [self.check(str(i), 0, 0, float(y)) for i, y in enumerate((0, 1, 2, 20, 21, 22))]
        floors = mm.assign_floors(checks, [('1F', None), ('2F', None)])
        self.assertEqual([floors[(c.x, c.z, c.y)] for c in checks], ['1F'] * 3 + ['2F'] * 3)

    def test_markers_of_one_floor_and_hand_ticks(self):
        rows = [{'id': 'a', 'name': 'A', 'category': 'chest', 'logic': 'exact',
                 'places': [{'map': 'D', 'x': 0, 'z': 0, 'y': 0}]},
                {'id': 'b', 'name': 'B', 'category': 'npc', 'logic': 'exact',
                 'places': [{'map': 'D', 'x': 30, 'z': 0, 'y': 20}]}]
        states = {'a': {'access': 'available'}, 'b': {'access': 'available', 'untracked': True}}
        floor_of = lambda c: '1F' if c.y < 10 else '2F'
        low = mm.markers(rows, states, 'D', floor='1F', floor_of=floor_of)
        high = mm.markers(rows, states, 'D', floor='2F', floor_of=floor_of)
        self.assertEqual([m.checks[0].id for m in low], ['a'])
        self.assertEqual([m.checks[0].id for m in high], ['b'])
        self.assertFalse(low[0].by_hand)
        self.assertTrue(high[0].by_hand)                 # no save flag: only a click clears it
        states['b']['completed'] = True
        self.assertFalse(mm.markers(rows, states, 'D', floor='2F', floor_of=floor_of)[0].by_hand)


class PinCorrections(unittest.TestCase):
    """Hand corrections of pins (tracker/map_pins.py)."""

    def rows(self):
        return [{'id': 'a', 'name': 'Chest A', 'category': 'chest', 'logic': 'exact',
                 'places': [{'map': 'KF_Child', 'area': 'KF', 'x': 1.0, 'z': 2.0, 'y': 3.0},
                            {'map': 'KF_Adult', 'area': 'KF', 'x': 1.0, 'z': 2.0, 'y': 3.0}]},
                {'id': 'b', 'name': 'Chest B', 'category': 'chest', 'logic': 'exact',
                 'places': [{'map': 'KF_Child', 'area': 'KF', 'x': 1.5, 'z': 2.0, 'y': 3.0}]}]

    def test_move_floor_hide_save_and_reload(self):
        from oot_rando.tracker import map_pins
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pins.json'
            pins = map_pins.Pins(path)
            rows = self.rows()
            self.assertIs(pins.apply(rows), rows)                       # nothing to change
            pins.set('KF', 'Chest A', x=10.12345, z=-4.0)
            pins.set('KF', 'Chest B', floor='1F')
            moved = pins.apply(rows)
            self.assertEqual([(p['x'], p['z']) for p in moved[0]['places']], [(10.123, -4.0)] * 2)  # both ages
            self.assertEqual(moved[0]['places'][0]['y'], 3.0)
            self.assertEqual(moved[1]['places'][0]['floor'], '1F')
            self.assertEqual(rows[0]['places'][0]['x'], 1.0)            # the tracker's rows are untouched
            pins.save()
            again = map_pins.Pins(path)
            self.assertEqual(again.get('KF', 'Chest A'), {'x': 10.123, 'z': -4.0})
            again.set('KF', 'Chest A', hidden=True)
            self.assertEqual(again.apply(rows)[0]['places'], [])
            again.reset('KF', 'Chest A')
            again.set('KF', 'Chest B', floor=None)
            self.assertEqual(again.pins, {})

    def test_editor_shows_every_check_alone(self):
        rows, states = self.rows(), {}
        self.assertEqual(len(mm.markers(rows, states, 'KF_Child')), 1)            # 0.5 m apart: one square
        self.assertEqual(len(mm.markers(rows, states, 'KF_Child', radius=-1)), 2)

    def test_shipped_file_is_valid(self):
        from oot_rando.tracker import map_pins
        data = json.loads(map_pins.DEFAULT_PATH.read_text(encoding='utf-8'))
        self.assertEqual(data['version'], 1)
        self.assertIsInstance(data['pins'], dict)


class Paper(unittest.TestCase):
    def test_map_sits_centred_on_its_paper_and_keeps_its_scale(self):
        from PIL import Image
        from oot_rando.tracker import map_images as mi
        image = Image.new('RGBA', (100, 72), (255, 0, 0, 255))
        paper = Image.new('RGBA', (262, 144), (200, 180, 120, 255))
        result = mi.on_paper(image, paper)
        self.assertEqual(result.size, (131, 72))
        self.assertEqual(result.getpixel((65, 36))[:3], (255, 0, 0))
        self.assertEqual(result.getpixel((2, 36))[:3], (200, 180, 120))
        calibration = {'x': 0.0, 'z': 0.0, 'height': 72.0}
        self.assertEqual(mi.world_rect(calibration, result.size)[1::2], mi.world_rect(calibration, image.size)[1::2])

    def test_paper_per_area(self):
        from oot_rando.tracker import map_images as mi
        images = mi.MapImages('/nonexistent', None)
        images.table = {'KokiriForest_Child': {}, 'GerudoValley_Adult': {}, 'InsideGanonCastle': {},
                        'ForestTemple': {'floors': [{'name': '1F', 'texture': 't'}]}}
        self.assertEqual([images.paper(m) for m in images.table],
                         ['Paper/LocalMapPaper_00', 'Paper/LocalMapPaper_Gerudo_00',
                          'Paper/LocalMapPaper_Ganon_00', 'Paper/LocalMapPaper_01'])


class PlacedByHand(unittest.TestCase):
    def test_a_check_without_place_gets_one_and_loses_it_on_reset(self):
        from oot_rando.tracker import map_pins
        rows = [{'id': 'g', 'name': 'KF Gift from Saria', 'category': 'npc', 'logic': 'exact', 'places': []}]
        with tempfile.TemporaryDirectory() as folder:
            pins = map_pins.Pins(Path(folder) / 'pins.json')
            pins.set('KokiriForest', 'KF Gift from Saria', maps=['KokiriForest_Child'], x=-20.5, z=4.0, floor=None)
            placed = pins.apply(rows)
            self.assertEqual(placed[0]['places'], [{'map': 'KokiriForest_Child', 'area': 'KokiriForest',
                                                    'x': -20.5, 'z': 4.0, 'y': 0.0, 'added': True},
                                                   {'map': 'KokiriForest_Adult', 'area': 'KokiriForest',
                                                    'x': -20.5, 'z': 4.0, 'y': 0.0, 'added': True}])
            self.assertEqual(len(mm.markers(placed, {}, 'KokiriForest_Child')), 1)
            pins.set('KokiriForest', 'KF Gift from Saria', x=-21.0, z=5.0)      # dragged later
            self.assertEqual(pins.apply(rows)[0]['places'][0]['x'], -21.0)
            pins.reset('KokiriForest', 'KF Gift from Saria')
            self.assertEqual(pins.apply(rows)[0]['places'], [])


class Links(unittest.TestCase):
    def test_links_are_saved_moved_and_removed(self):
        from oot_rando.tracker import map_pins
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pins.json'
            pins = map_pins.Pins(path)
            index = pins.add_link('KokiriForest_Child', 'InsideTheDekuTree', 102.04, 30.5)
            pins.move_link('KokiriForest_Child', index, 100.0, 31.0)
            pins.save()
            again = map_pins.Pins(path)
            self.assertEqual(again.links_on('KokiriForest_Child'), [{'to': 'InsideTheDekuTree', 'x': 100.0, 'z': 31.0}])
            again.remove_link('KokiriForest_Child', 0)
            self.assertEqual(again.links, {})


class LinkStatus(unittest.TestCase):
    def test_a_link_shows_how_much_of_its_map_is_open(self):
        def row(i):
            return {'id': i, 'name': i, 'places': [{'map': 'Deku', 'x': 0, 'z': 0}]}
        rows = [row('a'), row('b')]
        s = lambda **k: {i: ({'access': v} if v != 'done' else {'completed': True}) for i, v in k.items()}
        self.assertEqual(mm.map_status(rows, s(a='available', b='available'), 'Deku'), 'available')
        self.assertEqual(mm.map_status(rows, s(a='available', b='blocked'), 'Deku'), 'partial')
        self.assertEqual(mm.map_status(rows, s(a='blocked', b='unknown'), 'Deku'), 'unknown')   # as its checks: maybe
        self.assertEqual(mm.map_status(rows, s(a='blocked', b='blocked'), 'Deku'), 'blocked')
        self.assertEqual(mm.map_status(rows, s(a='done', b='available'), 'Deku'), 'available')
        self.assertEqual(mm.map_status(rows, s(a='done', b='done'), 'Deku'), 'cleared')
        self.assertIsNone(mm.map_status(rows, {}, 'Elsewhere'))


class OneAge(unittest.TestCase):
    def test_adult_maps_fold_into_the_child_map(self):
        rows = [{'id': 'a', 'places': [{'map': 'KokiriForest_Child', 'x': 0, 'z': 0}]},
                {'id': 'b', 'places': [{'map': 'KokiriForest_Adult', 'x': 1, 'z': 1}]},
                {'id': 'c', 'places': [{'map': 'KakarikoVillage_Child', 'x': 0, 'z': 0}]},
                {'id': 'd', 'places': [{'map': 'KakarikoVillage_Adult_Alternative', 'x': 0, 'z': 0}]},
                {'id': 'e', 'places': [{'map': 'GerudoFortress_Adult', 'x': 0, 'z': 0}]}]
        merged, into = mm.one_age(rows)
        self.assertEqual([r['places'][0]['map'] for r in merged],
                         ['KokiriForest_Child', 'KokiriForest_Child', 'KakarikoVillage_Child',
                          'KakarikoVillage_Adult', 'GerudoFortress_Adult'])   # Kakariko: an adult picture of its own
        self.assertEqual(rows[1]['places'][0]['map'], 'KokiriForest_Adult')      # rows left alone
        self.assertEqual([label for _, label, _ in mm.map_list(merged, ages=False)][0], 'Kokiri Forest')

    def test_links_move_and_arrows_turn(self):
        from oot_rando.tracker import map_pins
        with tempfile.TemporaryDirectory() as folder:
            pins = map_pins.Pins(Path(folder) / 'pins.json')
            pins.add_link('KokiriForest_Adult', 'LostWoods_Adult', 1.0, 2.0)
            self.assertTrue(pins.rename_maps({'KokiriForest_Adult': 'KokiriForest_Child',
                                              'LostWoods_Adult': 'LostWoods_Child'}))
            pins.point_link('KokiriForest_Child', 0, 90)
            pins.save()
            again = map_pins.Pins(Path(folder) / 'pins.json')
            self.assertEqual(again.links_on('KokiriForest_Child'),
                             [{'to': 'LostWoods_Child', 'x': 1.0, 'z': 2.0, 'angle': 90}])
            again.point_link('KokiriForest_Child', 0, 360)
            self.assertNotIn('angle', again.links_on('KokiriForest_Child')[0])


class OneAgeNoDoubles(unittest.TestCase):
    def test_a_check_on_both_maps_counts_once(self):
        rows = [{'id': 'a', 'places': [{'map': 'KokiriForest_Adult', 'x': 9, 'z': 9},
                                       {'map': 'KokiriForest_Child', 'x': 1, 'z': 1}]},
                {'id': 'b', 'places': [{'map': 'KokiriForest_Adult', 'x': 5, 'z': 5}]}]
        merged, _ = mm.one_age(rows)
        self.assertEqual(merged[0]['places'], [{'map': 'KokiriForest_Child', 'x': 1, 'z': 1}])
        self.assertEqual(mm.map_list(merged, ages=False)[0][2], 2)
        self.assertEqual([len(m.checks) for m in mm.markers(merged, {}, 'KokiriForest_Child')], [1, 1])


class AgeSwitch(unittest.TestCase):
    def test_one_map_per_area_for_the_age_chosen(self):
        maps = [('KokiriForest_Child', 'Kokiri Forest', 40), ('KokiriForest_Adult', 'Kokiri Forest', 38),
                ('InsideTheDekuTree', 'Deku Tree', 20), ('GerudoFortress_Adult', 'Gerudo Fortress', 9),
                ('KakarikoVillage_Child', 'Kakariko Village', 30),
                ('KakarikoVillage_Adult_Alternative', 'Kakariko Village (alt.)', 4)]
        self.assertEqual(mm.pick_age(maps, False), [
            ('KokiriForest_Child', 'Kokiri Forest', 40), ('InsideTheDekuTree', 'Deku Tree', 20),
            ('GerudoFortress_Adult', 'Gerudo Fortress (adult)', 9),
            ('KakarikoVillage_Child', 'Kakariko Village', 30),
            ('KakarikoVillage_Adult_Alternative', 'Kakariko Village (alt.) (adult)', 4)])
        self.assertEqual([n for n, _, _ in mm.pick_age(maps, True)], [
            'KokiriForest_Adult', 'InsideTheDekuTree', 'GerudoFortress_Adult', 'KakarikoVillage_Child',
            'KakarikoVillage_Adult_Alternative'])


class Groups(unittest.TestCase):
    def rows(self):
        def row(i, name):
            return {'id': i, 'name': name, 'category': 'full_chests', 'logic': 'exact',
                    'places': [{'map': 'KokiriForest_Child', 'area': 'KokiriForest', 'x': float(len(i)), 'z': 0.0}]}
        return [row('a', 'Chest 1'), row('bb', 'Chest 2'), row('ccc', 'Chest 3'), row('dddddddddddd', 'Far Chest')]

    def test_a_group_gathers_its_checks_into_one_named_marker(self):
        groups = [{'name': 'KF Midos Chests', 'x': 50.0, 'z': 50.0,
                   'checks': [['KokiriForest', 'Chest 1'], ['KokiriForest', 'Chest 3']]}]
        states = {'a': {'access': 'available'}, 'ccc': {'completed': True}}
        found = mm.markers(self.rows(), states, 'KokiriForest_Child', groups=groups, radius=-1)
        named = [m for m in found if m.name]
        self.assertEqual(len(named), 1)
        self.assertEqual(named[0].title(), 'KF Midos Chests')
        self.assertEqual([c.name for c in named[0].checks], ['Chest 1', 'Chest 3'])
        self.assertEqual((named[0].x, named[0].z, named[0].group), (50.0, 50.0, 0))
        self.assertEqual(named[0].status, 'available')        # what is left is available
        self.assertEqual(sorted(c.name for m in found if not m.name for c in m.checks), ['Chest 2', 'Far Chest'])

    def test_an_empty_group_shows_only_in_the_editor(self):
        groups = [{'name': 'Empty', 'x': 0.0, 'z': 0.0, 'checks': []}]
        self.assertFalse([m for m in mm.markers(self.rows(), {}, 'KokiriForest_Child', groups=groups) if m.name])
        shown = [m for m in mm.markers(self.rows(), {}, 'KokiriForest_Child', groups=groups, empty_groups=True)
                 if m.name]
        self.assertEqual(shown[0].status, 'cleared')

    def test_groups_are_saved(self):
        from oot_rando.tracker import map_pins
        with tempfile.TemporaryDirectory() as folder:
            pins = map_pins.Pins(Path(folder) / 'pins.json')
            index = pins.add_group('KokiriForest_Child', 'KF Midos Chests', 1.0, 2.0)
            pins.add_to_group('KokiriForest_Child', index, 'KokiriForest', 'Chest 1')
            pins.add_to_group('KokiriForest_Child', index, 'KokiriForest', 'Chest 2')
            pins.take_from_group('KokiriForest_Child', 'KokiriForest', 'Chest 1')
            pins.set('KokiriForest', 'Chest 2', icon='big_chest')
            pins.save()
            again = map_pins.Pins(Path(folder) / 'pins.json')
            self.assertEqual(again.groups_on('KokiriForest_Child'),
                             [{'name': 'KF Midos Chests', 'x': 1.0, 'z': 2.0, 'checks': [['KokiriForest', 'Chest 2']]}])
            self.assertEqual(again.get('KokiriForest', 'Chest 2'), {'icon': 'big_chest'})
            self.assertEqual(again.group_of('KokiriForest_Child', 'KokiriForest', 'Chest 2'), 0)


class Icons(unittest.TestCase):
    def test_default_icons(self):
        self.assertEqual(mm.default_icon('full_chests', 'KF Mido House Chest 1'), 'chest')
        self.assertEqual(mm.default_icon('vanilla_gs_token', 'KF GS Know It All House'), 'skulltula')
        self.assertEqual(mm.default_icon('vanilla_collectable', 'LW Freestanding PoH'), 'heart')
        self.assertEqual(mm.default_icon('vanilla_boss', 'Queen Gohma'), 'boss')
        self.assertEqual(mm.default_icon('', 'KF_pot_1 (adult)'), 'rupee')
        self.assertEqual(mm.default_icon('vanilla_npc', 'KF Gift from Saria'), 'square')

    def test_every_icon_art_is_extracted(self):
        from oot_rando.tracker import map_images as mi
        wanted = set(mi.UI_TEXTURES) | {'Icon/' + n for n in mi.ITEM_ICONS}
        self.assertLessEqual(set(mm.ICON_ART), wanted)


class Ages(unittest.TestCase):
    def test_the_ages_a_check_can_be_got_at(self):
        both = {'places': [{'map': 'KokiriForest_Child', 'age': 'child'}, {'map': 'KokiriForest_Adult', 'age': 'adult'}]}
        self.assertEqual(mm.row_ages(both), {'child', 'adult'})
        self.assertEqual(mm.row_ages({'places': [{'map': 'KokiriForest_Adult', 'age': 'adult'}]}), {'adult'})
        self.assertEqual(mm.row_ages({'places': [{'map': 'InsideTheDekuTree', 'age': None}]}), {'child', 'adult'})
        self.assertEqual(mm.row_ages({'name': 'KF_pot_1 (adult)'}), {'adult'})
        self.assertEqual(mm.row_ages({'name': 'KF Gift from Saria'}), {'child', 'adult'})
        self.assertEqual(mm.row_ages({'name': 'X (child)', 'places': [{'map': 'KokiriForest_Child', 'added': True}]}),
                         {'child'})


class BossPlaces(unittest.TestCase):
    def test_a_boss_reward_stands_with_its_heart(self):
        heart = {'id': 'InsideTheDekuTree#heart#1', 'zone': 'InsideTheDekuTree', 'category': 'full_bossheart',
                 'places': [{'map': 'InsideTheDekuTree', 'x': 17.3, 'z': 67.6}]}
        boss = {'id': 'boss#Queen Gohma', 'zone': 'InsideTheDekuTree', 'category': 'full_boss'}
        other = {'id': 'boss#King Dodongo', 'zone': 'DodongoCave', 'category': 'full_boss'}
        rows = mm.boss_places([heart, boss, other])
        self.assertEqual(rows[1]['places'], heart['places'])
        self.assertNotIn('places', rows[2])
        self.assertNotIn('places', boss)                     # the rows given are left alone


class OwnPlaces(unittest.TestCase):
    def test_a_check_in_two_areas_stays_on_its_own(self):
        bridge = {'id': 'b', 'zone': 'LostWood', 'places': [
            {'map': 'KokiriForest_Child', 'area': 'KokiriForest', 'x': -132.0, 'z': -16.0},
            {'map': 'LostWood_Child', 'area': 'LostWood', 'x': -49.0, 'z': 72.0}]}
        alone = {'id': 'a', 'zone': 'Somewhere', 'places': [{'map': 'KokiriForest_Child', 'area': 'KokiriForest'}]}
        rows = mm.own_places([bridge, alone])
        self.assertEqual([p['map'] for p in rows[0]['places']], ['LostWood_Child'])
        self.assertIs(rows[1], alone)
        self.assertEqual(len(bridge['places']), 2)


class SubAreas(unittest.TestCase):
    def test_lake_hylia_leaves_hyrule_field(self):
        lab = {'id': 'g', 'zone': 'HyruleField', 'name': 'LH GS Lab Wall (child)', 'places': [
            {'map': 'HyruleField_Child', 'area': 'HyruleField', 'age': 'child', 'x': 1.0, 'z': 2.0}]}
        sun = {'id': 's', 'zone': 'LakeHylia', 'name': 'LH Shoot the Sun', 'places': [
            {'map': 'HyruleField_Adult', 'area': 'HyruleField', 'age': 'adult', 'x': 3.0, 'z': 4.0}]}
        field = {'id': 'f', 'zone': 'HyruleField', 'name': 'HF Ocarina of Time Item', 'places': [
            {'map': 'HyruleField_Child', 'area': 'HyruleField'}]}
        rows = mm.sub_area_places([lab, sun, field])
        self.assertEqual([(p['map'], p['area']) for r in rows[:2] for p in r['places']],
                         [('LakeHylia_Child', 'LakeHylia'), ('LakeHylia_Adult', 'LakeHylia')])
        self.assertEqual(rows[0]['places'][0]['x'], 1.0)
        self.assertIs(rows[2], field)
        self.assertEqual(lab['places'][0]['map'], 'HyruleField_Child')


class OwnAgeMaps(unittest.TestCase):
    def test_market_keeps_its_adult_map(self):
        rows = [{'id': 'a', 'places': [{'map': 'Market_Child', 'x': 0, 'z': 0}]},
                {'id': 'b', 'places': [{'map': 'Market_Adult', 'x': 0, 'z': 0}]}]
        _, into = mm.one_age(rows)
        self.assertNotIn('Market_Adult', into)
        self.assertEqual(mm.age_map('Market_Child', 'adult'), 'Market_Adult')
        self.assertEqual(mm.age_map('Market_Adult', 'child'), 'Market_Child')
        self.assertEqual(mm.age_map('KokiriForest_Child', 'adult'), 'KokiriForest_Child')


class NamedZones(unittest.TestCase):
    def test_saria_gift_in_kokiri_forest(self):
        rows = [{'id': 'q', 'zone': 'LostWood', 'region': 'Lost Woods', 'name': 'KF Hyrule Exit Gift from Saria'},
                {'id': 'l', 'zone': 'LostWood', 'region': 'Lost Woods', 'name': 'LW Skull Kid'}]
        got = mm.named_zones(rows)
        self.assertEqual(got[0]['zone'], 'KokiriForest')
        self.assertEqual(got[1]['zone'], 'LostWood')
        self.assertEqual(rows[0]['zone'], 'LostWood')


class AgePairsAndNames(unittest.TestCase):
    def test_age_maps(self):
        self.assertEqual(mm.age_map('HyruleCastle', 'adult'), 'GanonCastle')
        self.assertEqual(mm.age_map('GanonCastle', 'child'), 'HyruleCastle')
        self.assertEqual(mm.age_map('ZoraFountain_Child', 'adult'), 'ZoraFountain_Adult')
        self.assertEqual(mm.age_map('GerudoValley_Adult', 'child'), 'GerudoValley_Child')

    def test_link_ages(self):
        self.assertEqual(mm.link_ages({}), 'both')
        self.assertEqual(mm.link_ages({'age': 'adult'}), 'adult')

    def test_mirage_desert(self):
        self.assertEqual(mm.shown_name('Wasteland Chest'), 'Mirage Desert Chest')
        self.assertEqual(mm.shown_name('Wasteland GS'), 'Mirage Desert GS')
        self.assertEqual(mm.shown_region('Haunted Wasteland'), 'Mirage Desert')
        self.assertEqual(mm.map_label('HountedWasteland_Child', ages=False), 'Mirage Desert')


class MergedAreas(unittest.TestCase):
    def test_inside_ganon_and_gtg(self):
        rows = [{'id': 'g', 'zone': 'InsideGanonCastle', 'region': "Ganon's Castle", 'name': 'Ganons Castle Boss Key Chest',
                 'places': [{'map': 'InsideGanonCastle', 'area': 'InsideGanonCastle', 'x': 1, 'z': 2}]},
                {'id': 't', 'zone': 'GerudoTrainingGround', 'region': 'Gerudo Training Ground', 'name': 'GTG Maze Path Final Chest'},
                {'id': 'k', 'zone': 'KokiriForest', 'region': 'Kokiri Forest', 'name': 'KF Kokiri Sword Chest'}]
        got = mm.merged_areas(rows)
        self.assertEqual((got[0]['zone'], got[0]['region'], got[0]['places']), ('GanonCastle', "Ganondorf's Castle", []))
        self.assertEqual(got[1]['zone'], 'GerudoFortress')
        self.assertIs(got[2], rows[2])
        self.assertTrue(rows[0]['places'])


class SharedPlaces(unittest.TestCase):
    def test_adult_rolling_goron_at_the_child_ones_place(self):
        rows = [{'id': 'c', 'name': 'GC Rolling Goron as Child', 'zone': 'GoronCity',
                 'places': [{'map': 'GoronCity_Child', 'area': 'GoronCity', 'age': 'child', 'x': 1.0, 'z': 2.0}]},
                {'id': 'a', 'name': 'GC Rolling Goron as Adult', 'zone': 'GoronCity'}]
        got = mm.shared_places(rows)
        self.assertEqual(got[1]['places'][0]['map'], 'GoronCity_Adult')
        self.assertEqual((got[1]['places'][0]['x'], got[1]['places'][0]['z']), (1.0, 2.0))
        self.assertEqual(mm.row_ages(got[1]), {'adult'})
        self.assertEqual(mm.row_ages(got[0]), {'child'})
        self.assertNotIn('places', rows[1])


class PinAges(unittest.TestCase):
    def test_hand_placed_pin_with_an_age(self):
        self.assertEqual(mm.row_ages({'name': 'LH Adult Fishing', 'places': [{'map': 'LakeHylia_Child', 'added': True, 'age': 'adult'}]}), {'adult'})
        self.assertEqual(mm.row_ages({'name': 'X', 'places': [{'map': 'LakeHylia_Child', 'added': True}]}), {'child', 'adult'})


class LonLonRanch(unittest.TestCase):
    def test_llr_checks_on_the_ranch_map(self):
        rows = [{'id': 't', 'name': 'LLR Tower Chest', 'zone': 'HyruleField', 'region': 'Hyrule Field',
                 'places': [{'map': 'HyruleField_Child', 'area': 'HyruleField', 'x': -152, 'z': 265}]},
                {'id': 'h', 'name': 'HF Cow Grotto Cow', 'zone': 'HyruleField', 'region': 'Hyrule Field',
                 'places': [{'map': 'HyruleField_Child', 'area': 'HyruleField', 'x': 0, 'z': 0}]}]
        got = mm.sub_area_places(rows)
        self.assertEqual((got[0]['places'][0]['map'], got[0]['region']), ('LonLonRanch_Child', 'Lon Lon Ranch'))
        self.assertEqual(got[1]['places'][0]['map'], 'HyruleField_Child')


class PinAgeOverride(unittest.TestCase):
    def test_game_placed_check_shown_at_one_age(self):
        from oot_rando.tracker import map_pins as mp
        import tempfile, os
        pins = mp.Pins(os.path.join(tempfile.mkdtemp(), 'p.json'))
        row = {'id': 'a', 'name': 'KF Kokiri Sword Chest', 'zone': 'KokiriForest',
               'places': [{'map': 'KokiriForest_Child', 'area': 'KokiriForest', 'x': 1, 'z': 2},
                          {'map': 'KokiriForest_Adult', 'area': 'KokiriForest', 'x': 1, 'z': 2}]}
        self.assertEqual(mm.row_ages(row), {'child', 'adult'})
        pins.set('KokiriForest', 'KF Kokiri Sword Chest', age='child')
        self.assertEqual(mm.row_ages(pins.apply([row])[0]), {'child'})
        pins.set('KokiriForest', 'KF Kokiri Sword Chest', age='both')
        self.assertEqual(mm.row_ages(pins.apply([row])[0]), {'child', 'adult'})


class CheckAges(unittest.TestCase):
    def test_sign_puzzle_chests_adult_only(self):
        row = {'id': 'GoronCity#10944569637726152230', 'name': 'GC Sign Puzzle Pass Chest', 'zone': 'GoronCity',
               'places': [{'map': 'GoronCity_Adult', 'area': 'GoronCity', 'age': 'adult', 'x': 1, 'z': 2},
                          {'map': 'GoronCity_Child', 'area': 'GoronCity', 'age': 'child', 'x': 1, 'z': 2}]}
        self.assertEqual(mm.row_ages(mm.fixed_ages([row])[0]), {'adult'})

    def test_official_names(self):
        self.assertEqual(mm.shown_region('Sacred Forest Meadow'), 'Sacred Grove')
        self.assertEqual(mm.shown_region("Dodongo's Cavern"), 'Dodongo Cavern')


class SameRule(unittest.TestCase):
    def test_fail_chest_follows_pass_chest(self):
        from oot_rando.tracker import check_twins as ct
        rows = [{'id': 'GoronCity#10944569637726152230', 'name': 'GC Sign Puzzle Pass Chest', 'logic': 'group'},
                {'id': 'GoronCity#9159710900681116662', 'name': 'GC Sign Puzzle Fail Chest', 'logic': 'junk'}]
        out = ct.same_rule(rows)
        self.assertEqual(out[1]['twin'], 'GoronCity#10944569637726152230')
        self.assertEqual(out[1]['logic'], 'group')


class GreatDekuTree(unittest.TestCase):
    def test_names(self):
        self.assertEqual(mm.shown_region('Deku Tree'), 'Great Deku Tree')
        self.assertEqual(mm.shown_region('Great Deku Tree'), 'Great Deku Tree')
        self.assertEqual(mm.shown_name('Deku Tree Basement Chest'), 'Great Deku Tree Basement Chest')
        self.assertEqual(mm.shown_name('LW Deku Tree Sprout Gift'), 'LW Deku Tree Sprout Gift')


class EvilDesertColossus(unittest.TestCase):
    def test_names(self):
        self.assertEqual(mm.shown_region('Desert Colossus'), 'Evil Desert Colossus')
        self.assertEqual(mm.shown_region('Evil Desert Colossus'), 'Evil Desert Colossus')


class AdultOnlyAreas(unittest.TestCase):
    def test_gerudo_areas(self):
        self.assertEqual(mm.area_of('GerudoFortress_Adult'), 'GerudoFortress')
        self.assertEqual(mm.shown_region('Gerudo Training Ground'), 'Gerudo Proving Grounds')


class GroupOrder(unittest.TestCase):
    def test_members_listed_in_group_order(self):
        rows = [{'id': 'b', 'name': 'Fortress HBA 1400 Points', 'zone': 'GerudoFortress', 'region': 'Gerudo Fortress',
                 'logic': 'vanilla', 'places': [{'map': 'GerudoFortress_Adult', 'area': 'GerudoFortress', 'x': 1, 'z': 1}]},
                {'id': 'a', 'name': 'Fortress HBA 750 Points', 'zone': 'GerudoFortress', 'region': 'Gerudo Fortress',
                 'logic': 'vanilla', 'places': [{'map': 'GerudoFortress_Adult', 'area': 'GerudoFortress', 'x': 1, 'z': 1}]}]
        groups = [{'name': 'HBA', 'x': 1, 'z': 1, 'checks': [['GerudoFortress', 'Fortress HBA 750 Points'],
                                                           ['GerudoFortress', 'Fortress HBA 1400 Points']]}]
        found = mm.markers(rows, {}, 'GerudoFortress_Adult', show_filler=True, groups=groups)
        self.assertEqual([c.name for c in found[0].checks], ['Fortress HBA 750 Points', 'Fortress HBA 1400 Points'])


class GroupOfOtherAge(unittest.TestCase):
    def test_adult_group_not_on_child_map(self):
        groups = [{'name': 'HBA', 'x': 1, 'z': 1, 'checks': [['GerudoFortress', 'Fortress HBA 750 Points']]},
                  {'name': 'New', 'x': 2, 'z': 2, 'checks': []}]
        found = mm.markers([], {}, 'GerudoFortress_Child', show_filler=True, groups=groups, empty_groups=True)
        self.assertEqual([m.name for m in found], ['New'])


class AdultZones(unittest.TestCase):
    def test_training_ground_checks_are_adult(self):
        row = {'id': 'g', 'name': 'Gerudo Training Ground Lobby Left Chest', 'zone': 'GerudoTrainingGround',
               'places': [{'map': 'GerudoTrainingGround', 'area': 'GerudoTrainingGround', 'x': 1, 'z': 2}]}
        self.assertEqual(mm.row_ages(mm.fixed_ages([row])[0]), {'adult'})


class GroupOfUnshuffledChecks(unittest.TestCase):
    def test_a_group_of_unshuffled_checks_is_not_shown(self):
        # 30/11: the tracker leaves unshuffled checks out of the rows (show unshuffled off).
        groups = [{'name': 'Pots', 'x': 1, 'z': 1, 'checks': [['Market', 'Market Guard House Child Pot 01'],
                                                            ['Market', 'Market Guard House Child Pot 02']]}]
        rows = [{'id': 'p2', 'name': 'Market Guard House Child Pot 02', 'zone': 'Market', 'region': 'Market',
                 'logic': 'group', 'places': [{'map': 'Market_Child', 'area': 'Market', 'x': 1, 'z': 1}]}]
        self.assertEqual(mm.markers([], {}, 'Market_Child', show_filler=True, groups=groups), [])
        self.assertEqual(mm.markers([], {}, 'Market_Child', show_filler=True, groups=groups, empty_groups=True), [])
        found = mm.markers(rows, {}, 'Market_Child', show_filler=True, groups=groups)
        self.assertEqual([c.name for c in found[0].checks], ['Market Guard House Child Pot 02'])


class BossFollowTests(unittest.TestCase):
    def test_a_boss_reward_follows_its_heart_unless_pinned_itself(self):
        from oot_rando.tracker import map_model as mm
        heart = {'id': 'h', 'category': 'full_bossheart', 'zone': 'ForestTemple', 'name': 'FoT Phantom Ganon Heart',
                 'places': [{'map': 'ForestTemple', 'area': 'ForestTemple', 'x': 1.0, 'z': 2.0, 'floor': 'B2'}]}
        boss = {'id': 'boss#Phantom Ganon', 'category': 'full_boss', 'zone': 'ForestTemple', 'name': 'Phantom Ganon',
                'places': [{'map': 'ForestTemple', 'area': 'ForestTemple', 'x': 9.0, 'z': 9.0}]}
        followed = mm.boss_follow([heart, boss], lambda row: False)
        self.assertEqual(followed[1]['places'], heart['places'])
        self.assertEqual(boss['places'][0]['x'], 9.0)                      # copied, not changed
        own = mm.boss_follow([heart, boss], lambda row: row['name'] == 'Phantom Ganon')
        self.assertEqual(own[1]['places'][0]['x'], 9.0)


class MovedCheckFloorTests(unittest.TestCase):
    def test_a_moved_check_never_moves_the_others(self):
        from types import SimpleNamespace as C
        from oot_rando.tracker import map_model as mm
        floors = [('B1', lambda x, z: x < 0), ('1F', lambda x, z: x >= 0)]
        game = [C(x=-5, z=0, y=0.0), C(x=-6, z=0, y=1.0), C(x=5, z=0, y=10.0), C(x=6, z=0, y=11.0)]
        before = mm.assign_floors(game, floors)
        moved = C(x=-7, z=0, y=30.0)                     # dragged far from its height
        after = mm.assign_floors(game, floors, extra=[moved])
        self.assertEqual({p: after[p] for p in before}, before)
        self.assertIn((moved.x, moved.z, moved.y), after)


class HandPlacedBothAgesTests(unittest.TestCase):
    def test_a_check_placed_on_one_age_map_shows_on_both(self):
        from oot_rando.tracker.map_pins import both_ages
        self.assertEqual(both_ages(['ZoraFountain_Child']), ['ZoraFountain_Child', 'ZoraFountain_Adult'])
        self.assertEqual(both_ages(['ZoraFountain_Child'], 'child'), ['ZoraFountain_Child'])
        self.assertEqual(both_ages(['Market_Child'], 'adult'), ['Market_Adult'])        # set to adult: the adult map
        self.assertEqual(both_ages(['Market_Adult', 'Market_Child'], 'adult'), ['Market_Adult'])
        self.assertEqual(both_ages(['ZoraFountain_Adult'], 'both'), ['ZoraFountain_Adult', 'ZoraFountain_Child'])
        self.assertEqual(both_ages(['InsideTheDekuTree']), ['InsideTheDekuTree'])
        self.assertEqual(both_ages(['Market_Child']), ['Market_Child'])      # the adult Market is a ruin


class LogicAgesTests(unittest.TestCase):
    def test_a_shared_map_shows_a_check_only_for_the_ages_the_logic_allows(self):
        rows = [{'id': 'a', 'name': 'FoT Map Chest', 'places': [{'map': 'ForestTemple', 'area': 'ForestTemple', 'age': None}]},
                {'id': 'b', 'name': 'Both', 'places': [{'map': 'ForestTemple', 'area': 'ForestTemple'}]},
                {'id': 'c', 'name': 'Pinned', 'places': [{'map': 'ForestTemple', 'area': 'ForestTemple', 'age': 'child'}]},
                {'id': 'd', 'name': 'Field', 'places': [{'map': 'KokiriForest_Child', 'area': 'KokiriForest'}]}]
        ages = {'a': {'adult'}, 'b': {'child', 'adult'}, 'c': {'adult'}, 'd': {'adult'}}
        marked = {row['id']: mm.row_ages(row) for row in mm.logic_ages(rows, ages)}
        self.assertEqual(marked['a'], {'adult'})
        self.assertEqual(marked['b'], {'child', 'adult'})
        self.assertEqual(marked['c'], {'child'})                  # its own age wins
        self.assertEqual(marked['d'], {'child'})                  # an age's own map: left as it is
        self.assertIs(mm.logic_ages(rows, {}), rows)


class DoubledNameTests(unittest.TestCase):
    def test_a_check_with_a_copy_for_each_age_keeps_its_age(self):
        rows = [{'zone': 'KakarikoVillage', 'name': 'KaK Skullhouse Grotto Hive 1 (child)'},
                {'zone': 'KakarikoVillage', 'name': 'KaK Skullhouse Grotto Hive 1 (adult)'},
                {'zone': 'KokiriForest', 'name': 'KF Shop Rupee (child)'}]
        try:
            mm.remember_doubled(rows)
            self.assertEqual(mm.shown_name('KaK Skullhouse Grotto Hive 1 (adult)'), 'KaK Skullhouse Grotto Hive 1 (adult)')
            self.assertEqual(mm.shown_name('KF Shop Rupee (child)'), 'KF Shop Rupee')
        finally:
            mm.remember_doubled([])
        self.assertEqual(mm.shown_name('KaK Skullhouse Grotto Hive 1 (adult)'), 'KaK Skullhouse Grotto Hive 1')
