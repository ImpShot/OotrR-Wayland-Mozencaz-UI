"""Remake shop wallet capacities, per-shop AP matching, 10-rupee shuffled slots, and Bombchu retention."""
import _src_path  # noqa: F401
from collections import Counter
import copy
import os
import unittest

from oot_rando.game.extra_sources import SHOP_EXCLUDED_PREFIXES, SHOP_ITEMS, match_sources, scan_map_sources, shop_groups
from oot_rando.game.item_forms import SHOP_PRICE
from oot_rando.logic import rando_options
from oot_rando.logic.rules import Logic, _SHOP_WALLET1, _SHOP_WALLET2, shop_needs_wallet, shop_rule
from oot_rando.logic.world import World
from oot_rando.randomizer.full_randomizer import prepare
from oot_rando.tracker.auto_tracker import TrackerSession


def _synthetic_remake_maps():
    """Synthetic maps mirroring the remake's eight shops across five map folders."""
    def shelves(actors, x_offset=0.0):
        return [{'Gyaml': actor, 'Hash': int(x_offset * 100) + index + 1,
                 'Translate': [x_offset + index * 0.5, 0.0, 0.0],
                 'Dynamic': {'ShopItemIndex': index}}
                for index, actor in enumerate(actors)]

    bazaar = ('Shop_Weapon_Shield_Deku', 'Shop_Weapon_Shield_Hylian', 'Shop_DekuNutBundle_01',
              'Shop_DekuStick', 'Shop_ArrowBundle_01', 'Shop_ArrowBundle_02',
              'Shop_BombBundle_01', 'Shop_DekuSeedBundle_01')
    potion = ('Shop_Bottle_GreenPotion', 'Shop_Bottle_RedPotion', 'Shop_Bottle_BlueFire',
              'Shop_Bottle_Bug', 'Shop_Bottle_Poe', 'Shop_Bottle_Fairy',
              'Shop_Bottle_Fish', 'Shop_DekuNutBundle_01')
    bombchu = ('Shop_BombchuBundle_01', 'Shop_BombchuBundle_02', 'Shop_BombchuBundle_03',
               'Shop_BombchuBundle_04', 'Shop_BombchuBundle_05', 'Shop_BombchuBundle_06',
               'Shop_BombchuBundle_07', 'Shop_BombchuBundle_08')
    kokiri = ('Shop_Weapon_Shield_Deku', 'Shop_DekuNutBundle_01', 'Shop_DekuNutBundle_02',
              'Shop_DekuStick', 'Shop_DekuSeedBundle_01', 'Shop_ArrowBundle_01',
              'Shop_ArrowBundle_02', 'Shop_Heart')
    goron = ('Shop_Armor_Goron', 'Shop_BombBundle_01', 'Shop_BombBundle_02',
             'Shop_BombBundle_03', 'Shop_BombBundle_04', 'Shop_Heart',
             'Shop_Bottle_RedPotion', 'Shop_DekuStick')
    zora = ('Shop_Armor_Zora', 'Shop_Bottle_Fish', 'Shop_Bottle_Fairy',
            'Shop_DekuNutBundle_01', 'Shop_ArrowBundle_01', 'Shop_ArrowBundle_02',
            'Shop_ArrowBundle_03', 'Shop_Bottle_RedPotion')
    return {
        'Banc/KokiriForest/KokiriForest_Child_Static.bcett.byml.zs': {'root': {'Actors': shelves(kokiri)}},
        'Banc/KokiriForest/KokiriForest_Adult_Static.bcett.byml.zs': {'root': {'Actors': shelves(kokiri)}},
        'Banc/Market/Market_Child_Static.bcett.byml.zs': {
            'root': {'Actors': shelves(bazaar, 0.0) + shelves(potion, 30.0) + shelves(bombchu, 60.0)}},
        'Banc/KakarikoVillage/KakarikoVillage_Adult_Static.bcett.byml.zs': {
            'root': {'Actors': shelves(bazaar, 0.0) + shelves(potion, 30.0)}},
        'Banc/GoronCity/GoronCity_Child_Static.bcett.byml.zs': {'root': {'Actors': shelves(goron)}},
        'Banc/GoronCity/GoronCity_Adult_Static.bcett.byml.zs': {'root': {'Actors': shelves(goron)}},
        'Banc/ZoraDomain/ZoraDomain_Child_Static.bcett.byml.zs': {'root': {'Actors': shelves(zora)}},
        'Banc/ZoraDomain/ZoraDomain_Adult_Static.bcett.byml.zs': {'root': {'Actors': shelves(zora)}},
    }


class ShopWalletLogicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = World()
        cls.extra = scan_map_sources(_synthetic_remake_maps())

    def test_market_and_kakariko_shops_match_one_to_one(self):
        logic = Logic(self.data, {'open_forest': 'closed_deku'})
        matched = match_sources(copy.deepcopy(self.extra), self.data, logic, set())
        groups = shop_groups(matched)
        regions_by_cluster = {}
        for gid, key in groups.items():
            ap = matched[gid]['ap']
            self.assertEqual(len(ap), 8, key)
            regions = {logic.location_region[loc] for loc in ap}
            self.assertEqual(len(regions), 1, (key, regions))
            regions_by_cluster[key] = next(iter(regions))
        self.assertEqual(set(regions_by_cluster.values()), {
            'KF Kokiri Shop', 'Market Bazaar', 'Market Potion Shop', 'Market Bombchu Shop',
            'Kak Bazaar', 'Kak Potion Shop Front', 'GC Shop', 'ZD Shop'})

    def test_goron_tunic_shelf_needs_two_wallets(self):
        options = dict(rando_options.defaults(), shuffle_npc_gifts=True, shopsanity='4')
        ctx = prepare(self.data, options, {}, [], 'goron-wallet', extra=copy.deepcopy(self.extra))
        tunic_gid = next(gid for gid, e in ctx.matches.items() if e['vanilla'] == 'Buy Goron Tunic')
        self.assertNotIn(tunic_gid, ctx.shuffled)
        vloc = 'Remake|' + tunic_gid
        self.assertEqual(ctx.base[vloc], 'Buy Goron Tunic')

        # Adult Link with 1 Progressive Wallet (500 rupees) cannot afford the 600-rupee Goron Tunic.
        # Sweep only the tunic shelf and heated DMC check so unshuffled skulltula house wallets stay out.
        places = {vloc: 'Buy Goron Tunic', 'DMC Wall Freestanding PoH': None}
        adult_one_wallet = Counter({
            'Time Travel': 1, 'Ocarina': 1, 'Bomb Bag': 1,
            'Progressive Strength Upgrade': 1, 'Progressive Hookshot': 1,
            'Progressive Wallet': 1,
        })
        _, reached_one, _ = ctx.logic.sweep(places, ctx.logic.new_state(adult_one_wallet))
        self.assertNotIn(vloc, reached_one)
        self.assertNotIn('DMC Wall Freestanding PoH', reached_one)

        # With 2 Progressive Wallets (1000 rupees), the tunic is bought and opens heated DMC checks.
        adult_two_wallets = Counter(dict(adult_one_wallet, **{'Progressive Wallet': 2}))
        _, reached_two, _ = ctx.logic.sweep(places, ctx.logic.new_state(adult_two_wallets))
        self.assertIn(vloc, reached_two)
        self.assertIn('DMC Wall Freestanding PoH', reached_two)

    def test_shuffled_ten_rupee_slots_need_only_entering_the_shop(self):
        self.assertLessEqual(SHOP_PRICE, 200)
        options = dict(rando_options.defaults(), zora_fountain='open', shopsanity='all')
        ctx = prepare(self.data, options, {}, [], 'ten-rupees', extra=copy.deepcopy(self.extra))
        logic = ctx.logic
        by_region = {}
        for gid in ctx.shuffled:
            region = logic.location_region[ctx.matches[gid]['ap'][0]]
            by_region.setdefault(region, []).append('Remake|' + gid)

        # Child Link with zero wallets, zero bottles, zero bombchus, and no Bomb Bag reaches
        # Market Bazaar, Market Potion Shop, and Market Bombchu Shop 10-rupee checks immediately.
        placements = {vloc: None for gids in by_region.values() for vloc in gids}
        _, child_start, _ = logic.sweep(placements, logic.new_state(Counter()))
        for region in ('KF Kokiri Shop', 'Market Bazaar', 'Market Potion Shop', 'Market Bombchu Shop'):
            for vloc in by_region[region]:
                self.assertIn(vloc, child_start, (region, vloc))
        for region in ('Kak Bazaar', 'Kak Potion Shop Front'):
            for vloc in by_region[region]:
                self.assertNotIn(vloc, child_start, (region, vloc))

        # Child Link reaching Goron Shop and Zora Shop buys 10-rupee shuffled slots without
        # Time Travel, wallets, bottles, or Bomb Bag (Zelda's Letter + Strength reach GC Shop;
        # Zelda's Lullaby + Silver Scale reach ZD Shop).
        child_shops = Counter({'Zeldas Letter': 1, 'Progressive Strength Upgrade': 1,
                               'Ocarina': 1, 'Zeldas Lullaby': 1, 'Progressive Scale': 1})
        _, child_reached, _ = logic.sweep(placements, logic.new_state(child_shops))
        for region in ('GC Shop', 'ZD Shop'):
            for vloc in by_region[region]:
                self.assertIn(vloc, child_reached, (region, vloc))

        # Adult Link reaches Kakariko Bazaar and Kakariko Potion Shop 10-rupee slots with 0 wallets/bottles.
        _, adult_reached, _ = logic.sweep(placements, logic.new_state(Counter({'Time Travel': 1})))
        for region in ('Kak Bazaar', 'Kak Potion Shop Front'):
            for vloc in by_region[region]:
                self.assertIn(vloc, adult_reached, (region, vloc))

    def test_keep_purchases_retains_wallet_free_bombchu_and_gates_forced_expensive_packs(self):
        for mode in ('5', '6', '7', '8'):
            for idx in range(6):
                options = dict(rando_options.defaults(), shopsanity=mode)
                ctx = prepare(self.data, options, {}, [], f'chu-{mode}-{idx}', extra=copy.deepcopy(self.extra))
                kept_chus = [e['vanilla'] for gid, e in ctx.matches.items()
                             if e['source'] == 'shop' and 'Bombchu' in e['vanilla'] and gid not in ctx.shuffled]
                self.assertTrue(any(not shop_needs_wallet(item) for item in kept_chus), (mode, idx, kept_chus))
                if mode == '8':
                    self.assertEqual(len(kept_chus), 1, (idx, kept_chus))

        # Replay / forced edge case: if only a > 200-rupee Bombchu pack ('Buy Bombchu (20)') stays
        # unshuffled, logic requires Progressive Wallet in addition to found_bombchus.
        chu_shelves = {gid: e for gid, e in self.extra.items() if 'Bombchu' in e['vanilla']}
        expensive = sorted(gid for gid, e in chu_shelves.items() if shop_needs_wallet(e['vanilla']))
        forced = set(chu_shelves) - {expensive[0]}
        options = dict(rando_options.defaults(), shopsanity='7')
        ctx = prepare(self.data, options, {}, [], 'forced-expensive-chu',
                      extra=copy.deepcopy(self.extra), forced=forced)
        kept_vloc = 'Remake|' + expensive[0]
        self.assertEqual(ctx.base[kept_vloc], 'Buy Bombchu (20)')
        places = {kept_vloc: 'Buy Bombchu (20)'}
        _, no_wallet, _ = ctx.logic.sweep(places, ctx.logic.new_state(Counter({'Bomb Bag': 1})))
        self.assertNotIn(kept_vloc, no_wallet)
        _, with_wallet, _ = ctx.logic.sweep(places, ctx.logic.new_state(
            Counter({'Bomb Bag': 1, 'Progressive Wallet': 1})))
        self.assertIn(kept_vloc, with_wallet)

    def test_tracker_fixed_items_follow_remake_shop_virtuals(self):
        for mode in ('4', 'all'):
            options = dict(rando_options.defaults(), shopsanity=mode)
            ctx = prepare(self.data, options, {}, [], f'tracker-{mode}', extra=copy.deepcopy(self.extra))
            checks = {}
            for gid, entry in ctx.matches.items():
                shuffled = gid in ctx.shuffled
                checks[gid] = {
                    'location': 'Remake|' + gid,
                    'item': 'Rupees (5)' if shuffled else entry['vanilla'],
                    'actor': 'Shop_Rando_TBox_Rupee_Blue' if shuffled else entry['before'],
                }
            fixed = TrackerSession.fixed_items(self.data, ctx.logic, checks)
            self.assertFalse(any(self.data.location_type(loc) == 'Shop' for loc in fixed))
            if mode == 'all':
                self.assertFalse(any('#shop#' in loc for loc in fixed))
            else:
                self.assertIn('Buy Goron Tunic', fixed.values())
                self.assertIn('Buy Deku Shield', fixed.values())
                for gid in ctx.shuffled:
                    self.assertNotIn('Remake|' + gid, fixed)


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP not set')
class GameWalletAndPriceTests(unittest.TestCase):
    """Verify wallet capacities and every shop actor's BuyingPrice against RSDB in the NUP."""

    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import Byml, decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        nup = Nup(os.environ['OOT_NUP'])
        try:
            d = dictionaries(nup)
            members = effective_members(nup)
            rsdb_path = next(k for k in members if 'PouchActorInfo' in k)
            cls.rows = {row['__RowId']: row
                        for row in Byml(decompress(nup.read(members[rsdb_path]), d)).root
                        if '__RowId' in row}
            cls.shop_actors = sorted(
                path[len('Pack/Actor/'):-len('.pack.zs')]
                for path in members
                if path.startswith('Pack/Actor/Shop_') and path.endswith('.pack.zs')
                and not path[len('Pack/Actor/'):].startswith(SHOP_EXCLUDED_PREFIXES)
                and not path[len('Pack/Actor/'):].startswith('Shop_Rando')
            )
        finally:
            nup.stream.close()

    def test_wallet_capacities_are_200_500_1000(self):
        wallets = {name: int(row['AfterExpansionMaxNum'])
                   for name, row in self.rows.items() if name.startswith('Item_Wallet_')}
        self.assertEqual(wallets, {
            'Item_Wallet_Small': 200,
            'Item_Wallet_Medium': 500,
            'Item_Wallet_Large': 1000,
        })

    def test_every_shop_shelf_price_matches_wallet_tier(self):
        self.assertTrue(self.shop_actors)
        for actor in self.shop_actors:
            price = int(self.rows[actor]['BuyingPrice'])
            item = SHOP_ITEMS.get(actor, f'Remake: {actor}')
            rule = shop_rule(item) or ''
            if price <= 200:
                self.assertFalse(shop_needs_wallet(item), (actor, price, item))
                self.assertNotIn('Progressive_Wallet', rule, (actor, price, item))
            elif price <= 500:
                self.assertIn(item, _SHOP_WALLET1, (actor, price, item))
                self.assertIn('Progressive_Wallet', rule, (actor, price, item))
                self.assertNotIn('(Progressive_Wallet, 2)', rule, (actor, price, item))
            else:
                self.assertLessEqual(price, 1000, (actor, price, item))
                self.assertIn(item, _SHOP_WALLET2, (actor, price, item))
                self.assertIn('(Progressive_Wallet, 2)', rule, (actor, price, item))


if __name__ == '__main__':
    unittest.main()
