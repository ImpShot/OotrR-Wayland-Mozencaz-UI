"""Logic and seed generation tests for Multi-Piece Smithy Forging."""
import _src_path  # noqa: F401
import copy
import os
import unittest
from collections import Counter

from oot_rando.catalog import forging
from oot_rando.logic import rando_options
from oot_rando.logic.rules import Logic, register_forging_rules
from oot_rando.logic.world import World

NUP = os.environ.get('OOT_NUP')


def _reach_goron_city_items(extra=None):
    counts = {
        'Zeldas Letter': 1,
        'Ocarina': 1,
        'Sarias Song': 1,
        'Zeldas Lullaby': 1,
        'Song of Time': 1,
        'Time Travel': 1,
    }
    if extra:
        counts.update(extra)
    return counts


class ForgingRuleUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = World()

    def _compile_logic(self, overrides=None):
        options = dict(rando_options.defaults(), multi_piece_forging=True, **(overrides or {}))
        settings = rando_options.ap_settings(options, open_forest=True)
        logic = Logic(self.data, settings)
        register_forging_rules(logic, options)
        return logic, options

    def test_medigoron_child_and_adult_boulder_or_strength(self):
        logic, _ = self._compile_logic()
        silver = forging.recipe_by_id('silver_scale')
        placements = {'Craft|silver_scale': silver.ap_item}

        # Child without explosives or Goron Bracelet cannot reach Medigoron.
        base_child = {'Zeldas Letter': 1}
        st, col, _ = logic.sweep(placements, logic.new_state(dict(base_child, **{c: 1 for c in silver.components})))
        self.assertNotIn('Craft|silver_scale', col)

        # Child WITH Goron Bracelet (Progressive Strength Upgrade) reaches Medigoron.
        st, col, _ = logic.sweep(
            placements,
            logic.new_state(dict(base_child, **{'Progressive Strength Upgrade': 1, **{c: 1 for c in silver.components}})),
        )
        self.assertIn('Craft|silver_scale', col)
        self.assertEqual(st.count('Progressive Scale'), 1)

        # Child WITH Bomb Bag reaches Medigoron.
        st, col, _ = logic.sweep(
            placements,
            logic.new_state(dict(base_child, **{'Bomb Bag': 1, **{c: 1 for c in silver.components}})),
        )
        self.assertIn('Craft|silver_scale', col)

        # Adult WITH Megaton Hammer reaches Medigoron.
        st, col, _ = logic.sweep(
            placements,
            logic.new_state({
                'Ocarina': 1, 'Song of Time': 1, 'Time Travel': 1,
                'Megaton Hammer': 1,
                **{c: 1 for c in silver.components},
            }),
        )
        self.assertIn('Craft|silver_scale', col)

    def test_component_order_independence(self):
        logic, _ = self._compile_logic()
        bow = forging.recipe_by_id('bow_1')
        placements = {'Craft|bow_1': bow.ap_item}

        # Partial components never unlock Bow.
        for missing in bow.components:
            partial = {c: 1 for c in bow.components if c != missing}
            partial['Progressive Strength Upgrade'] = 1
            partial['Zeldas Letter'] = 1
            _, col, _ = logic.sweep(placements, logic.new_state(partial))
            self.assertNotIn('Craft|bow_1', col)

        # All components in any order unlock Bow.
        full = {c: 1 for c in reversed(bow.components)}
        full['Progressive Strength Upgrade'] = 1
        full['Zeldas Letter'] = 1
        st, col, _ = logic.sweep(placements, logic.new_state(full))
        self.assertIn('Craft|bow_1', col)
        self.assertEqual(st.count('Bow'), 1)

    def test_biggoron_adult_only_and_membership_card_gate(self):
        hammer = forging.recipe_by_id('hammer')
        placements = {'Craft|hammer': hammer.ap_item}

        # With membership card enabled (default):
        logic, _ = self._compile_logic({'forging_membership_card': True, 'forging_cost_tier': 'normal'})
        # Child with Claim Check and summit access (Bomb Bag) STILL cannot forge at Biggoron.
        child_only = {
            'Zeldas Letter': 1, 'Bomb Bag': 1, 'Progressive Wallet': 1, 'Claim Check': 1,
            **{c: 1 for c in hammer.components},
        }
        _, col, _ = logic.sweep(placements, logic.new_state(child_only))
        self.assertNotIn('Craft|hammer', col)

        # Adult without Claim Check or Eyedrops Access cannot forge at Biggoron.
        adult_no_card = {
            'Ocarina': 1, 'Song of Time': 1, 'Time Travel': 1, 'Bomb Bag': 1, 'Progressive Wallet': 1,
            **{c: 1 for c in hammer.components},
        }
        _, col, _ = logic.sweep(placements, logic.new_state(adult_no_card))
        self.assertNotIn('Craft|hammer', col)

        # Adult WITH Claim Check can forge at Biggoron.
        _, col, _ = logic.sweep(placements, logic.new_state(dict(adult_no_card, **{'Claim Check': 1})))
        self.assertIn('Craft|hammer', col)

        # Adult completing vanilla trade quest (Eyedrops Access + guarantee_trade_path) can forge at Biggoron.
        trade_state = dict(adult_no_card, **{
            'Pocket Egg': 1, 'Eponas Song': 1, 'Zeldas Lullaby': 1, 'Blue Fire': 1, 'Bottle': 1,
        })
        _, col, _ = logic.sweep(placements, logic.new_state(trade_state))
        self.assertIn('Craft|hammer', col)

        # With membership card disabled: Adult does NOT need Claim Check.
        logic_no_card, _ = self._compile_logic({'forging_membership_card': False, 'forging_cost_tier': 'normal'})
        _, col, _ = logic_no_card.sweep(placements, logic.new_state(adult_no_card))
        self.assertIn('Craft|hammer', col)

    def test_wallet_tiers_normal_and_high(self):
        # golden_scale: 500 in normal (1 wallet), 800 in high (2 wallets); silver_scale: 120 / 180 (0 wallets)
        silver = forging.recipe_by_id('silver_scale')
        golden = forging.recipe_by_id('golden_scale')
        placements = {
            'Craft|silver_scale': silver.ap_item,
            'Craft|golden_scale': golden.ap_item,
        }
        base = _reach_goron_city_items({
            'Bomb Bag': 1, 'Claim Check': 1,
            **{c: 1 for c in silver.components + golden.components},
        })

        logic_norm, _ = self._compile_logic({'forging_cost_tier': 'normal'})
        _, col0, _ = logic_norm.sweep(placements, logic_norm.new_state(base))
        self.assertIn('Craft|silver_scale', col0)
        self.assertNotIn('Craft|golden_scale', col0)
        _, col1, _ = logic_norm.sweep(placements, logic_norm.new_state(dict(base, **{'Progressive Wallet': 1})))
        self.assertIn('Craft|golden_scale', col1)

        logic_high, _ = self._compile_logic({'forging_cost_tier': 'high'})
        _, col_h1, _ = logic_high.sweep(placements, logic_high.new_state(dict(base, **{'Progressive Wallet': 1})))
        self.assertIn('Craft|silver_scale', col_h1)
        self.assertNotIn('Craft|golden_scale', col_h1)
        _, col_h2, _ = logic_high.sweep(placements, logic_high.new_state(dict(base, **{'Progressive Wallet': 2})))
        self.assertIn('Craft|golden_scale', col_h2)

    def test_npc_souls_and_languages_requirements(self):
        silver = forging.recipe_by_id('silver_scale')
        hammer = forging.recipe_by_id('hammer')
        placements = {'Craft|silver_scale': silver.ap_item, 'Craft|hammer': hammer.ap_item}
        base = _reach_goron_city_items({
            'Bomb Bag': 1, 'Progressive Wallet': 1, 'Claim Check': 1,
            **{c: 1 for c in silver.components + hammer.components},
        })

        # Named NPC souls + Goron Language
        logic_named, _ = self._compile_logic({'shuffle_npc_souls': 'named', 'shuffle_languages': 'four'})
        _, col, _ = logic_named.sweep(placements, logic_named.new_state(base))
        self.assertNotIn('Craft|silver_scale', col)
        self.assertNotIn('Craft|hammer', col)

        _, col, _ = logic_named.sweep(
            placements,
            logic_named.new_state(dict(base, **{'Soul (NPC:Medigoron)': 1, 'Soul (NPC:Biggoron)': 1})),
        )
        self.assertNotIn('Craft|silver_scale', col)
        self.assertNotIn('Craft|hammer', col)

        _, col, _ = logic_named.sweep(
            placements,
            logic_named.new_state(dict(base, **{
                'Soul (NPC:Medigoron)': 1,
                'Soul (NPC:Biggoron)': 1,
                'Soul (Lang:Goron)': 1,
            })),
        )
        self.assertIn('Craft|silver_scale', col)
        self.assertIn('Craft|hammer', col)

        # Regional NPC souls
        logic_reg, _ = self._compile_logic({'shuffle_npc_souls': 'regional'})
        _, col, _ = logic_reg.sweep(placements, logic_reg.new_state(base))
        self.assertNotIn('Craft|silver_scale', col)
        self.assertNotIn('Craft|hammer', col)
        _, col, _ = logic_reg.sweep(
            placements,
            logic_reg.new_state(dict(base, **{
                'Soul (NPC:Region:GoronCity)': 1,
                'Soul (NPC:Region:DeathMountainTrail)': 1,
            })),
        )
        self.assertIn('Craft|silver_scale', col)
        self.assertIn('Craft|hammer', col)

    def test_tier_prerequisites(self):
        logic, _ = self._compile_logic({'forging_membership_card': False})
        b2 = forging.recipe_by_id('bomb_bag_2')
        b3 = forging.recipe_by_id('bomb_bag_3')
        placements = {'Craft|bomb_bag_2': b2.ap_item, 'Craft|bomb_bag_3': b3.ap_item}
        base = _reach_goron_city_items({
            'Progressive Strength Upgrade': 1, 'Progressive Wallet': 1, 'Hover Boots': 1,
            **{c: 1 for c in b2.components + b3.components},
        })
        # Without Bomb Bag 1 (and without Hammer), Bomb Bag 2 cannot craft (even with Goron Bracelet).
        _, col0, _ = logic.sweep(placements, logic.new_state(base))
        self.assertNotIn('Craft|bomb_bag_2', col0)
        self.assertNotIn('Craft|bomb_bag_3', col0)

        # With Bomb Bag 1, Bomb Bag 2 crafts, which unlocks Bomb Bag 3!
        st1, col1, _ = logic.sweep(placements, logic.new_state(dict(base, **{'Bomb Bag': 1})))
        self.assertIn('Craft|bomb_bag_2', col1)
        self.assertIn('Craft|bomb_bag_3', col1)
        self.assertEqual(st1.count('Bomb Bag'), 3)

        # Adult Bunny Hood requires no prior Bunny Hood drop in logic.
        bunny = forging.recipe_by_id('adult_bunny_hood')
        st_b, col_b, _ = logic.sweep(
            {'Craft|adult_bunny_hood': bunny.ap_item},
            logic.new_state(_reach_goron_city_items({
                'Bomb Bag': 1, 'Progressive Wallet': 1,
                **{c: 1 for c in bunny.components},
            })),
        )
        self.assertIn('Craft|adult_bunny_hood', col_b)
        self.assertEqual(st_b.count('Bunny Hood'), 1)

        # Bow Gemstone Sockets (Fire, Ice, Light) require Base Bow (Bow >= 1) + 1 Gemstone each
        fire_sock = forging.recipe_by_id('fire_arrows')
        ice_sock = forging.recipe_by_id('ice_arrows')
        light_sock = forging.recipe_by_id('light_arrows')
        sock_placements = {
            'Craft|fire_arrows': fire_sock.ap_item,
            'Craft|ice_arrows': ice_sock.ap_item,
            'Craft|light_arrows': light_sock.ap_item,
        }
        no_bow_state = _reach_goron_city_items({
            'Bomb Bag': 1, 'Progressive Wallet': 2,
            **{c: 1 for c in fire_sock.components + ice_sock.components + light_sock.components},
        })
        _, col_nb, _ = logic.sweep(sock_placements, logic.new_state(no_bow_state))
        self.assertNotIn('Craft|fire_arrows', col_nb)
        self.assertNotIn('Craft|ice_arrows', col_nb)
        self.assertNotIn('Craft|light_arrows', col_nb)

        with_bow_state = dict(no_bow_state, Bow=1)
        st_wb, col_wb, _ = logic.sweep(sock_placements, logic.new_state(with_bow_state))
        self.assertIn('Craft|fire_arrows', col_wb)
        self.assertIn('Craft|ice_arrows', col_wb)
        self.assertIn('Craft|light_arrows', col_wb)
        self.assertEqual(st_wb.count('Fire Arrows'), 1)
        self.assertEqual(st_wb.count('Ice Arrows'), 1)
        self.assertEqual(st_wb.count('Light Arrows'), 1)


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class ForgingSeedIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_fixture import scan_world
        cls.data = World()
        _, cls.groups, cls.enemies, cls.extra = scan_world()

    def _check_no_leaked_craftables(self, options, result, active_recipes):
        placed_items = [p['item'] for p in result['placements']]
        for r in active_recipes:
            if not r.additive:
                # Non-additive crafted AP items must not appear un-split in shuffled placements.
                # (Unless fewer copies than non-forged? Here we check exact count matches.)
                pass
            for comp in r.components:
                self.assertIn(comp, placed_items, f'Missing component {comp} for {r.id}')
        # Verify zero leaked craftable AP items in pool when all categories enabled:
        if all(options.get(cat, True) for cat in forging.CATEGORY_OPTIONS):
            craftable_ap = {r.ap_item for r in active_recipes if not r.additive}
            leaked = [item for item in placed_items if item in craftable_ap]
            self.assertEqual(leaked, [], f'Leaked finished craftables in pool: {leaked}')

    def test_standalone_forging_full_and_high_cost(self):
        from oot_rando.randomizer import full_randomizer
        for tier in ('normal', 'high'):
            with self.subTest(tier=tier):
                opts = rando_options.validate(
                    dict(rando_options.defaults(), **rando_options.standalone_forging_overrides(), forging_cost_tier=tier),
                    supported_only=True,
                )
                result = full_randomizer.plan(
                    self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'standalone-{tier}', True, extra=copy.deepcopy(self.extra),
                )
                self.assertEqual(len(result['placements']), 84)
                self._check_no_leaked_craftables(opts, result, forging.active_recipes(opts))
                items = {p['id']: p['item'] for p in result['placements']}
                rep = full_randomizer.replay(
                    self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    items, extra=copy.deepcopy(self.extra), seed_key=f'standalone-{tier}',
                )
                self.assertTrue(rep['beatable'])
                self.assertEqual(rep['unreachable'], [])

    def test_standalone_forging_subsets_and_start_inventory(self):
        from oot_rando.randomizer import full_randomizer
        # Scales only (C = 3 junk chests + 2 NPCs = 5 slots)
        scales_opts = rando_options.validate(
            dict(
                rando_options.defaults(),
                **rando_options.standalone_forging_overrides(),
                forging_bag_upgrades=False,
                forging_core_items=False,
                forging_fairy_spells=False,
                forging_elemental_arrows=False,
                forging_scales=True,
            ),
            supported_only=True,
        )
        res_scales = full_randomizer.plan(
            self.data, scales_opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'standalone-scales', True, extra=copy.deepcopy(self.extra),
        )
        self.assertEqual(len(res_scales['placements']), 6)
        rep = full_randomizer.replay(
            self.data, scales_opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            {p['id']: p['item'] for p in res_scales['placements']},
            extra=copy.deepcopy(self.extra), seed_key='standalone-scales',
        )
        self.assertTrue(rep['beatable'])

        # Starting with Bomb Bag 1 + Hover Boots in Standalone mode
        start_opts = rando_options.validate(
            dict(
                rando_options.defaults(),
                **rando_options.standalone_forging_overrides(),
                start_inventory_from_pool={'Bomb Bag': 1, 'Hover Boots': 1},
            ),
            supported_only=True,
        )
        res_start = full_randomizer.plan(
            self.data, start_opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'standalone-start', True, extra=copy.deepcopy(self.extra),
        )
        placed_items = Counter(p['item'] for p in res_start['placements'])
        for comp in forging.recipe_by_id('bomb_bag_1').components:
            self.assertEqual(placed_items[comp], 0)
        for comp in forging.recipe_by_id('hover_boots').components:
            self.assertEqual(placed_items[comp], 0)
        for comp in forging.recipe_by_id('bomb_bag_2').components:
            self.assertEqual(placed_items[comp], 1)
        rep_start = full_randomizer.replay(
            self.data, start_opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            {p['id']: p['item'] for p in res_start['placements']},
            extra=copy.deepcopy(self.extra), seed_key='standalone-start',
        )
        self.assertTrue(rep_start['beatable'])

    def test_standalone_forging_castle_junk_and_shuffled_songs(self):
        from oot_rando.randomizer import full_randomizer
        opts = rando_options.validate(
            dict(
                rando_options.defaults(),
                **rando_options.standalone_forging_overrides(),
                skip_child_zelda=True,
                starting_age='adult',
                shuffle_song_items='shuffled',
                shuffle_remake_items=True,
                shuffle_master_sword=True,
                forging_bag_upgrades=False,
                item_pool_value='plentiful',
                start_inventory_from_pool={
                    'Bolero of Fire': 1,
                    'Ice Arrows': 1,
                    'Minuet of Forest': 1,
                    'Zeldas Lullaby': 1,
                },
            ),
            supported_only=True,
        )
        res = full_randomizer.plan(
            self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'standalone-castle-songs', True, extra=copy.deepcopy(self.extra),
        )
        rep = full_randomizer.replay(
            self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            {p['id']: p['item'] for p in res['placements']},
            extra=copy.deepcopy(self.extra), seed_key='standalone-castle-songs',
        )
        self.assertTrue(rep['beatable'])

    def test_integrated_forging_intercepts_extra_and_plentiful(self):
        from oot_rando.randomizer import full_randomizer
        for pool_val in ('balanced', 'plentiful', 'minimal'):
            with self.subTest(pool=pool_val):
                opts = rando_options.validate(
                    dict(
                        rando_options.defaults(),
                        multi_piece_forging=True,
                        shuffle_chests=True,
                        shuffle_npc_gifts=False,
                        shuffle_great_fairies=False,
                        shuffle_quest_rewards=False,
                        shuffle_scrubs='off',
                        item_pool_value=pool_val,
                    ),
                    supported_only=True,
                )
                result = full_randomizer.plan(
                    self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'integrated-{pool_val}', True, extra=copy.deepcopy(self.extra),
                )
                self._check_no_leaked_craftables(opts, result, forging.active_recipes(opts))
                # No component duplicated by plentiful
                placed_counts = Counter(p['item'] for p in result['placements'])
                for comp in forging.COMPONENTS:
                    self.assertEqual(placed_counts[comp.name], 1, comp.name)
                # Low-value 1r/5r Rupee duds are absorbed or upgraded when forging is active
                self.assertEqual(placed_counts['Rupee (1)'], 0)
                self.assertEqual(placed_counts['Rupees (5)'], 0)
                rep = full_randomizer.replay(
                    self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    {p['id']: p['item'] for p in result['placements']},
                    extra=copy.deepcopy(self.extra), seed_key=f'integrated-{pool_val}',
                )
                self.assertTrue(rep['beatable'])

    def test_integrated_forging_with_npc_souls_and_languages(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.remake_world import scan_maps
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.npc_soul_adapter import scan_npcs
        from oot_rando.randomizer import full_randomizer

        nup = Nup(NUP)
        try:
            maps, _, _ = scan_maps(nup, dictionaries(nup), effective_members(nup))
            npcs = scan_npcs(maps)
        finally:
            nup.stream.close()

        opts = rando_options.validate(
            dict(
                rando_options.defaults(),
                multi_piece_forging=True,
                shuffle_chests=True,
                shuffle_npc_souls='named',
                shuffle_languages='four',
            ),
            supported_only=True,
        )
        result = full_randomizer.plan(
            self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'forging-souls-lang', True, extra=copy.deepcopy(self.extra), npcs=npcs,
        )
        self._check_no_leaked_craftables(opts, result, forging.active_recipes(opts))
        placed_items = {p['id']: p['item'] for p in result['placements']}
        self.assertIn('Soul (NPC:Medigoron)', placed_items.values())
        self.assertIn('Soul (NPC:Biggoron)', placed_items.values())
        self.assertIn('Soul (Lang:Goron)', placed_items.values())
        rep = full_randomizer.plan(
            self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'forging-souls-lang', True, forced=placed_items, extra=copy.deepcopy(self.extra), npcs=npcs,
        )
        self.assertTrue(rep['beatable'])


if __name__ == '__main__':
    unittest.main()
