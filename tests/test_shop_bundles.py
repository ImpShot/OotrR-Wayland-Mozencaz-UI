"""Remake shop shelves: the pack each one really sells, apart from the AP logic name it stands for."""
import _src_path  # noqa: F401
import os
import unittest

from oot_rando.game.extra_sources import SHOP_BUNDLES, SHOP_ITEMS, shop_ware_label


class ShopBundleTests(unittest.TestCase):
    def test_bombchu_shelves_sell_the_remake_packs(self):
        sold = {actor: amount for actor, (ware, amount) in SHOP_BUNDLES.items() if ware == 'Bombchus'}
        self.assertEqual(sold, {
            'Shop_BombchuBundle_01': 10, 'Shop_BombchuBundle_02': 20, 'Shop_BombchuBundle_03': 1,
            'Shop_BombchuBundle_04': 3, 'Shop_BombchuBundle_05': 5, 'Shop_BombchuBundle_06': 8,
            'Shop_BombchuBundle_07': 15, 'Shop_BombchuBundle_08': 30})

    def test_labels_name_the_real_pack(self):
        self.assertEqual(shop_ware_label('Shop_BombchuBundle_08'), 'Bombchus (30)')
        self.assertEqual(shop_ware_label('Shop_BombchuBundle_05'), 'Bombchus (5)')
        self.assertEqual(shop_ware_label('Shop_ArrowBundle_02'), 'Arrows (30)')
        self.assertIsNone(shop_ware_label('Shop_Bottle_Fish'))
        self.assertIsNone(shop_ware_label(''))
        self.assertIsNone(shop_ware_label(None))

    def test_logic_names_stay_ap_items(self):
        # The logic keeps its AP names (and the check labels built from them): only 5/10/20 exist.
        from oot_rando.logic.world import World
        items = World().item_table
        for actor in SHOP_BUNDLES:
            if actor in SHOP_ITEMS:
                self.assertIn(SHOP_ITEMS[actor], items, actor)
        self.assertEqual(SHOP_ITEMS['Shop_BombchuBundle_08'], 'Buy Bombchu (20)')

    def test_tracker_and_spoiler_show_the_real_pack(self):
        from oot_rando.game.tracking_metadata import reward_label
        from oot_rando.randomizer.spoiler_report import _original
        self.assertEqual(reward_label('Buy Bombchu (20)', 'Shop_BombchuBundle_08'), 'Bombchus (30)')
        self.assertEqual(reward_label('Buy Bombchu (5)', 'Shop_BombchuBundle_04'), 'Bombchus (3)')
        self.assertEqual(_original('Shop_BombchuBundle_07', 'Market'), 'Bombchus (15)')
        self.assertEqual(_original('Shop_DekuSeedBundle_02', 'Market'), 'Deku Seeds (10)')
        # A shuffled shelf's reward is named by its new item, never by the old pack.
        self.assertEqual(reward_label('Rupees (5)', 'Shop_Rando_TBox_Rupee_Blue'), 'Blue Rupee')


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP not set')
class GameShelves(unittest.TestCase):
    """Every ammunition shelf of the game is listed, with the amount its pack gives."""

    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(os.environ['OOT_NUP'])
        cls.d = dictionaries(cls.nup)
        cls.members = effective_members(cls.nup)
        cls.decompress = staticmethod(decompress)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def bundle(self, actor):
        """(BundleActor name, BundleActorNum) of a shelf's own pouch component (parents followed)."""
        from oot_rando.formats import byml_codec
        from oot_rando.formats.inspect_resources import sarc
        files = sarc(self.decompress(self.nup.read(self.members[f'Pack/Actor/{actor}.pack.zs']), self.d))
        by_name = {path.rsplit('/', 1)[-1].split('.')[0]: byml_codec.load(raw)['root']
                   for path, raw in files.items() if 'PouchContentParam/' in path}
        own = [path for path in files if 'PouchContentParam/' in path and f'/{actor}.' in path]
        root = by_name[actor] if own else next(r for r in by_name.values() if r.get('IsBundle'))
        merged = dict(root)
        parent = root.get('$parent', '')
        while parent:
            stem = parent.rsplit('/', 1)[-1].split('.')[0]
            if stem not in by_name:
                break
            merged = dict(by_name[stem], **merged)
            parent = by_name[stem].get('$parent', '')
        bundle_actor = (merged.get('BundleActor') or '').rsplit('/', 1)[-1].split('.')[0]
        return bundle_actor, int(merged.get('BundleActorNum', 1))

    def test_amounts_match_the_packs(self):
        wares = {'Item_Arrow_Normal': 'Arrows', 'Item_Bomb': 'Bombs', 'Item_Bombchu': 'Bombchus',
                 'Item_DekuNut': 'Deku Nuts', 'Item_DekuSeed': 'Deku Seeds', 'Item_DekuStick': 'Deku Sticks'}
        found = {}
        for path in self.members:
            if not (path.startswith('Pack/Actor/Shop_') and path.endswith('.pack.zs')):
                continue
            actor = path[len('Pack/Actor/'):-len('.pack.zs')]
            if 'Bundle' not in actor or actor.startswith(('Shop_Board_', 'Shop_Heart')):
                continue
            bundle_actor, amount = self.bundle(actor)
            found[actor] = (wares[bundle_actor], amount)
        self.assertEqual(found, SHOP_BUNDLES)


if __name__ == '__main__':
    unittest.main()
