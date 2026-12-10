"""Black-box acceptance tests for Multi-Piece Smithy Forging (R1-R4 & follow-ups)."""
import _src_path  # noqa: F401
import copy
import importlib.util
import os
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from oot_rando.catalog import forging
from oot_rando.logic import rando_options
from oot_rando.logic.rules import Logic, register_forging_rules
from oot_rando.logic.world import World

NUP = os.environ.get('OOT_NUP')

FORGING_OPTION_NAMES = (
    'multi_piece_forging',
    'forging_bag_upgrades',
    'forging_scales',
    'forging_core_items',
    'forging_fairy_spells',
    'forging_elemental_arrows',
    'forging_membership_card',
    'forging_cost_tier',
)


def _child_gc_access(**extra):
    counts = {'Zeldas Letter': 1, 'Progressive Strength Upgrade': 1}
    counts.update(extra)
    return counts


def _adult_summit_access(**extra):
    counts = {
        'Ocarina': 1,
        'Song of Time': 1,
        'Time Travel': 1,
        'Bomb Bag': 1,
        'Progressive Wallet': 1,
        'Claim Check': 1,
    }
    counts.update(extra)
    return counts


class ForgingToggleAndCatalogAcceptanceTests(unittest.TestCase):
    def test_default_off_preserves_vanilla_and_seed_identity(self):
        defaults = rando_options.defaults()
        self.assertIs(defaults['multi_piece_forging'], False)
        self.assertEqual(forging.active_recipes(defaults), ())
        self.assertEqual(forging.active_components(defaults), ())
        self.assertFalse(rando_options.is_standalone_forging(defaults))

        recorded = rando_options.recorded(defaults)
        for name in FORGING_OPTION_NAMES:
            self.assertNotIn(name, recorded, name)
            self.assertIn(name, rando_options.REMAKE_ONLY)
            self.assertIn(name, rando_options.UNRECORDED)
            self.assertEqual(rando_options.BY_NAME[name].tab, 'Forging')
            self.assertTrue(rando_options.BY_NAME[name].help.strip(), name)

        logic = Logic(World(), rando_options.ap_settings(defaults, open_forest=True))
        register_forging_rules(logic, defaults)
        self.assertEqual(logic.virtual_rules, {})

    def test_recipe_catalog_smithy_tiers_categories_and_safety(self):
        self.assertEqual(len(forging.RECIPES), 30)
        self.assertEqual(len(forging.COMPONENTS), 84)

        # 2nd-tier bag upgrades @ Medigoron, 3rd/final-tier bag upgrades @ Biggoron
        bag_medigoron = {'bomb_bag_2', 'bow_2', 'slingshot_2', 'stick_2', 'nut_2'}
        bag_biggoron = {'bomb_bag_3', 'bow_3', 'slingshot_3', 'stick_3', 'nut_3'}
        for rid in bag_medigoron:
            r = forging.recipe_by_id(rid)
            self.assertEqual(r.category, 'forging_bag_upgrades')
            self.assertEqual(r.smithy, 'medigoron')
        for rid in bag_biggoron:
            r = forging.recipe_by_id(rid)
            self.assertEqual(r.category, 'forging_bag_upgrades')
            self.assertEqual(r.smithy, 'biggoron')

        # Scales
        silver = forging.recipe_by_id('silver_scale')
        golden = forging.recipe_by_id('golden_scale')
        self.assertEqual((silver.smithy, silver.ap_item), ('medigoron', 'Progressive Scale'))
        self.assertEqual((golden.smithy, golden.ap_item), ('biggoron', 'Progressive Scale'))
        self.assertEqual(golden.prereq, ('Progressive Scale', 1))

        # Core progression + Adult Bunny Hood
        core_med = {'slingshot_1', 'boomerang', 'bomb_bag_1', 'bow_1', 'hookshot_1', 'lens'}
        core_big = {'longshot', 'hammer', 'mirror_shield', 'iron_boots', 'hover_boots', 'adult_bunny_hood'}
        self.assertEqual({r.id for r in forging.RECIPES if r.category == 'forging_core_items'}, core_med | core_big)
        for rid in core_med:
            self.assertEqual(forging.recipe_by_id(rid).smithy, 'medigoron')
        for rid in core_big:
            self.assertEqual(forging.recipe_by_id(rid).smithy, 'biggoron')
        bunny = forging.recipe_by_id('adult_bunny_hood')
        self.assertTrue(bunny.additive)
        self.assertEqual(bunny.output_actor, 'Item_Mask_Bunny')

        # Fairy Spells & Elemental Arrows
        self.assertEqual(forging.recipe_by_id('dins_fire').smithy, 'medigoron')
        self.assertEqual(forging.recipe_by_id('farores_wind').smithy, 'medigoron')
        self.assertEqual(forging.recipe_by_id('nayrus_love').smithy, 'biggoron')
        self.assertEqual(forging.recipe_by_id('fire_arrows').smithy, 'medigoron')
        self.assertEqual(forging.recipe_by_id('ice_arrows').smithy, 'biggoron')
        self.assertEqual(forging.recipe_by_id('light_arrows').smithy, 'biggoron')

        # Anti-deadlock safety: Strength & Wallet are never craftable
        crafted_ap = {r.ap_item for r in forging.RECIPES}
        self.assertNotIn('Progressive Strength Upgrade', crafted_ap)
        self.assertNotIn('Progressive Wallet', crafted_ap)

        # Tiered costs increase across low <= normal <= high and Medigoron < Biggoron
        for r in forging.RECIPES:
            self.assertLessEqual(r.cost_low, r.cost_normal, r.id)
            self.assertLessEqual(r.cost_normal, r.cost_high, r.id)
            if r.smithy == 'medigoron':
                self.assertLessEqual(r.cost_normal, 200, r.id)
            else:
                self.assertGreaterEqual(r.cost_normal, 250, r.id)

        # Every component has valid actor name <= 25 chars and round-trips through remake_world
        from oot_rando.game.remake_world import actor_item, item_actor
        for c in forging.COMPONENTS:
            self.assertLessEqual(len(c.actor), 25)
            self.assertRegex(c.actor, r'^Item_Part_[A-Za-z0-9_]+$')
            self.assertEqual(item_actor(c.name, 'KokiriForest'), c.actor)
            self.assertEqual(actor_item(c.actor, 'KokiriForest'), c.name)


class ForgingLogicAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = World()

    def _logic(self, overrides=None):
        options = dict(rando_options.defaults(), multi_piece_forging=True, **(overrides or {}))
        settings = rando_options.ap_settings(options, open_forest=True)
        logic = Logic(self.world, settings)
        register_forging_rules(logic, options)
        return logic, options

    def test_medigoron_child_or_adult_with_strength_or_explosives(self):
        logic, _ = self._logic()
        bow = forging.recipe_by_id('bow_1')
        placements = {'Craft|bow_1': bow.ap_item}
        parts = {c: 1 for c in bow.components}

        # Child without strength/explosives cannot reach Medigoron
        _, col = logic.sweep(placements, logic.new_state({'Zeldas Letter': 1, **parts}))[:2]
        self.assertNotIn('Craft|bow_1', col)

        # Child with Goron Bracelet reaches Medigoron
        _, col = logic.sweep(placements, logic.new_state(_child_gc_access(**parts)))[:2]
        self.assertIn('Craft|bow_1', col)

        # Child with Bomb Bag reaches Medigoron
        _, col = logic.sweep(placements, logic.new_state({'Zeldas Letter': 1, 'Bomb Bag': 1, **parts}))[:2]
        self.assertIn('Craft|bow_1', col)

        # Adult with Megaton Hammer reaches Medigoron
        _, col = logic.sweep(
            placements,
            logic.new_state({'Ocarina': 1, 'Song of Time': 1, 'Time Travel': 1, 'Megaton Hammer': 1, **parts}),
        )[:2]
        self.assertIn('Craft|bow_1', col)

        # Missing any component blocks crafting; any order succeeds
        for omitted in bow.components:
            missing = _child_gc_access(**{c: 1 for c in bow.components if c != omitted})
            _, col = logic.sweep(placements, logic.new_state(missing))[:2]
            self.assertNotIn('Craft|bow_1', col)
        _, col = logic.sweep(placements, logic.new_state(_child_gc_access(**{c: 1 for c in reversed(bow.components)})))[:2]
        self.assertIn('Craft|bow_1', col)

    def test_biggoron_requires_adult_and_death_mountain_summit(self):
        logic, _ = self._logic({'forging_membership_card': True})
        big_recipes = [forging.recipe_by_id(rid) for rid in (
            'hammer', 'golden_scale', 'adult_bunny_hood', 'nayrus_love', 'ice_arrows', 'light_arrows', 'bomb_bag_3',
        )]
        placements = {f'Craft|{r.id}': r.ap_item for r in big_recipes}
        all_parts = {c: 1 for r in big_recipes for c in r.components}

        # Child with Summit access, Claim Check, Wallets, prereqs & parts STILL cannot forge at Biggoron
        child_state = {
            'Zeldas Letter': 1,
            'Bomb Bag': 2,
            'Progressive Scale': 1,
            'Progressive Wallet': 2,
            'Claim Check': 1,
            **all_parts,
        }
        _, col = logic.sweep(placements, logic.new_state(child_state))[:2]
        for r in big_recipes:
            self.assertNotIn(f'Craft|{r.id}', col)

        # Adult with Death Mountain Trail entrance blocked (no boulder break/Bolero/etc.) cannot reach Summit
        adult_no_summit = {
            'Ocarina': 1,
            'Song of Time': 1,
            'Time Travel': 1,
            'Progressive Wallet': 2,
            'Claim Check': 1,
            'Progressive Scale': 1,
            'Bomb Bag': 0,
            **all_parts,
        }
        _, col = logic.sweep(placements, logic.new_state(adult_no_summit))[:2]
        for r in big_recipes:
            self.assertNotIn(f'Craft|{r.id}', col)

        # Adult with Death Mountain Summit access unlocks Biggoron recipes (once prereqs met)
        adult_summit = _adult_summit_access(**{
            'Bomb Bag': 2,
            'Bow': 1,
            'Progressive Scale': 1,
            'Progressive Wallet': 2,
            **all_parts,
        })
        _, col = logic.sweep(placements, logic.new_state(adult_summit))[:2]
        for r in big_recipes:
            self.assertIn(f'Craft|{r.id}', col)

    def test_wallet_tier_gating_across_cost_tiers(self):
        # Verify <=200 -> 0, 201-500 -> 1, >500 -> 2 across low/normal/high tiers
        test_cases = [
            # (recipe_id, {tier: expected_wallets})
            ('fire_arrows', {'low': 0, 'normal': 0, 'high': 1}),      # 100 / 180 / 250
            ('iron_boots', {'low': 0, 'normal': 1, 'high': 1}),       # 200 / 350 / 500
            ('hammer', {'low': 1, 'normal': 1, 'high': 2}),           # 250 / 400 / 650
            ('golden_scale', {'low': 1, 'normal': 1, 'high': 2}),     # 300 / 500 / 800
            ('light_arrows', {'low': 1, 'normal': 1, 'high': 2}),     # 350 / 500 / 800
        ]
        for tier in ('low', 'normal', 'high'):
            logic, _ = self._logic({'forging_cost_tier': tier, 'forging_membership_card': True})
            for rid, expected in test_cases:
                r = forging.recipe_by_id(rid)
                needed_wallets = expected[tier]
                self.assertEqual(forging.wallet_tier(forging.recipe_cost(r, tier)), needed_wallets)
                placements = {f'Craft|{rid}': r.ap_item}
                base = _adult_summit_access(
                    **{'Bow': 1, 'Progressive Strength Upgrade': 1, 'Progressive Scale': 1, **{c: 1 for c in r.components}}
                )
                if needed_wallets > 0:
                    low_state = dict(base, **{'Progressive Wallet': needed_wallets - 1})
                    _, col = logic.sweep(placements, logic.new_state(low_state))[:2]
                    self.assertNotIn(f'Craft|{rid}', col, (tier, rid, needed_wallets))
                ok_state = dict(base, **{'Progressive Wallet': needed_wallets})
                _, col = logic.sweep(placements, logic.new_state(ok_state))[:2]
                self.assertIn(f'Craft|{rid}', col, (tier, rid, needed_wallets))

    def test_npc_souls_and_languages_gating(self):
        silver = forging.recipe_by_id('silver_scale')
        bunny = forging.recipe_by_id('adult_bunny_hood')
        placements = {'Craft|silver_scale': silver.ap_item, 'Craft|adult_bunny_hood': bunny.ap_item}
        base = _adult_summit_access(**{c: 1 for c in silver.components + bunny.components})

        for soul_mode, req_med, req_big in (
            ('named', 'Soul (NPC:Medigoron)', 'Soul (NPC:Biggoron)'),
            ('all', 'Soul (NPC:Medigoron)', 'Soul (NPC:Biggoron)'),
            ('regional', 'Soul (NPC:Region:GoronCity)', 'Soul (NPC:Region:DeathMountainTrail)'),
        ):
            with self.subTest(soul_mode=soul_mode):
                logic, _ = self._logic({'shuffle_npc_souls': soul_mode, 'shuffle_languages': 'four'})
                # Missing souls and language
                _, col = logic.sweep(placements, logic.new_state(base))[:2]
                self.assertNotIn('Craft|silver_scale', col)
                self.assertNotIn('Craft|adult_bunny_hood', col)

                # Souls without Goron language
                _, col = logic.sweep(placements, logic.new_state(dict(base, **{req_med: 1, req_big: 1})))[:2]
                self.assertNotIn('Craft|silver_scale', col)
                self.assertNotIn('Craft|adult_bunny_hood', col)

                # Goron language without NPC souls
                _, col = logic.sweep(placements, logic.new_state(dict(base, **{'Soul (Lang:Goron)': 1})))[:2]
                self.assertNotIn('Craft|silver_scale', col)
                self.assertNotIn('Craft|adult_bunny_hood', col)

                # Only Medigoron soul + Goron language
                _, col = logic.sweep(
                    placements,
                    logic.new_state(dict(base, **{req_med: 1, 'Soul (Lang:Goron)': 1})),
                )[:2]
                self.assertIn('Craft|silver_scale', col)
                self.assertNotIn('Craft|adult_bunny_hood', col)

                # Both NPC souls + Goron language
                _, col = logic.sweep(
                    placements,
                    logic.new_state(dict(base, **{req_med: 1, req_big: 1, 'Soul (Lang:Goron)': 1})),
                )[:2]
                self.assertIn('Craft|silver_scale', col)
                self.assertIn('Craft|adult_bunny_hood', col)

    def test_membership_card_toggle_and_trade_quest_path(self):
        biggoron_recipes = [r for r in forging.RECIPES if r.smithy == 'biggoron']
        silver = forging.recipe_by_id('silver_scale')
        placements = {f'Craft|{r.id}': r.ap_item for r in biggoron_recipes}
        placements['Craft|silver_scale'] = silver.ap_item
        prereq_items = {
            'Bomb Bag': 2,
            'Bow': 2,
            'Slingshot': 2,
            'Deku Stick Capacity': 1,
            'Deku Nut Capacity': 1,
            'Progressive Scale': 1,
            'Progressive Hookshot': 1,
            'Progressive Wallet': 2,
        }
        parts = {c: 1 for r in biggoron_recipes for c in r.components}
        parts.update({c: 1 for c in silver.components})

        logic_card, _ = self._logic({'forging_membership_card': True})
        no_card_state = {
            'Ocarina': 1,
            'Song of Time': 1,
            'Time Travel': 1,
            **prereq_items,
            **parts,
        }
        # Medigoron still works without Claim Check; ALL 15 Biggoron recipes are blocked
        _, col = logic_card.sweep(placements, logic_card.new_state(no_card_state))[:2]
        self.assertIn('Craft|silver_scale', col)
        for r in biggoron_recipes:
            self.assertNotIn(f'Craft|{r.id}', col, r.id)

        # Holding Claim Check unlocks ALL 15 Biggoron recipes
        _, col = logic_card.sweep(placements, logic_card.new_state(dict(no_card_state, **{'Claim Check': 1})))[:2]
        for r in biggoron_recipes:
            self.assertIn(f'Craft|{r.id}', col, r.id)

        # Completing vanilla Adult Trade Quest up to Eyedrops Access unlocks Biggoron recipes
        trade_state = dict(no_card_state, **{
            'Pocket Egg': 1,
            'Eponas Song': 1,
            'Zeldas Lullaby': 1,
            'Blue Fire': 1,
            'Bottle': 1,
        })
        _, col = logic_card.sweep(placements, logic_card.new_state(trade_state))[:2]
        for r in biggoron_recipes:
            self.assertIn(f'Craft|{r.id}', col, r.id)

        # With forging_membership_card=False, Biggoron recipes unlock without Claim Check
        logic_open, _ = self._logic({'forging_membership_card': False})
        _, col = logic_open.sweep(placements, logic_open.new_state(no_card_state))[:2]
        for r in biggoron_recipes:
            self.assertIn(f'Craft|{r.id}', col, r.id)


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class ForgingSeedGenerationAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_fixture import scan_world
        cls.world = World()
        _, cls.groups, cls.enemies, cls.extra = scan_world()

    def _check_no_unsplit_leaks(self, options, result, prep_base):
        active = forging.active_recipes(options)
        placed_items = [p['item'] for p in result['placements']]
        placed_counts = Counter(placed_items)

        # Every active component must be placed once (unless skipped via start_inventory_from_pool)
        start_inv = options.get('start_inventory_from_pool', {})
        for r in active:
            if not r.additive and start_inv.get(r.ap_item, 0) >= r.tier:
                continue
            for comp in r.components:
                self.assertEqual(placed_counts[comp], 1, (r.id, comp))

        # Every active recipe must have a Craft|<id> node in base
        for r in active:
            if not r.additive and start_inv.get(r.ap_item, 0) >= r.tier:
                continue
            self.assertEqual(prep_base.get(f'Craft|{r.id}'), r.ap_item, r.id)

        # Zero un-split non-additive craftable items in shuffled placements or non-Craft base when all categories active
        if all(options.get(cat, True) for cat in forging.CATEGORY_OPTIONS):
            craftable_ap = {r.ap_item for r in active if not r.additive}
            leaked_shuffled = [p['item'] for p in result['placements'] if p['item'] in craftable_ap]
            self.assertEqual(leaked_shuffled, [], f'Leaked craftables in shuffled pool: {leaked_shuffled}')
            leaked_base = {
                loc: val for loc, val in prep_base.items()
                if not loc.startswith('Craft|') and val in craftable_ap
            }
            self.assertEqual(leaked_base, {}, f'Leaked craftables at unshuffled base locations: {leaked_base}')

    def test_default_off_seed_has_zero_forging(self):
        from oot_rando.randomizer import full_randomizer
        opts = rando_options.validate(rando_options.defaults(), supported_only=True)
        prep = full_randomizer.prepare(
            self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'acc-default-off', True, extra=copy.deepcopy(self.extra),
        )
        self.assertEqual([k for k in prep.base if k.startswith('Craft|')], [])
        self.assertEqual(prep.logic.virtual_rules, {})
        res = full_randomizer.plan(
            self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'acc-default-off', True, extra=copy.deepcopy(self.extra),
        )
        for p in res['placements']:
            self.assertFalse(forging.is_forging_component(p['item']), p)

    def test_standalone_mode_solvable_all_recipes_and_vanilla_preserved(self):
        from oot_rando.randomizer import full_randomizer
        for tier in ('low', 'normal', 'high'):
            with self.subTest(tier=tier):
                opts = rando_options.validate(
                    dict(rando_options.defaults(), **rando_options.standalone_forging_overrides(), forging_cost_tier=tier),
                    supported_only=True,
                )
                self.assertTrue(rando_options.is_standalone_forging(opts))
                prep = full_randomizer.prepare(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'acc-standalone-{tier}', True, extra=copy.deepcopy(self.extra),
                )
                res = full_randomizer.plan(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'acc-standalone-{tier}', True, extra=copy.deepcopy(self.extra),
                )
                self.assertEqual(len(res['placements']), 84)
                self._check_no_unsplit_leaks(opts, res, prep.base)

                # Every shuffled entry in Standalone mode must be either an intercepted craftable or a vanilla junk chest
                for gid, entry in prep.shuffled.items():
                    is_intercepted = full_randomizer.forging_in_scope(entry, opts, forging.active_recipes(opts))
                    is_junk_chest = (
                        entry.get('source', 'chest') == 'chest'
                        and entry.get('vanilla', '').startswith(full_randomizer.STANDALONE_JUNK_PREFIXES)
                    )
                    self.assertTrue(is_intercepted or is_junk_chest, (gid, entry.get('vanilla'), entry.get('source')))

                # Non-forging locations (e.g., Skulltulas, Songs, Cows, Shops) remain completely vanilla
                for p in res['placements']:
                    self.assertNotIn(p['source'], ('skulltula', 'song', 'cow', 'shop'), p)

                rep = full_randomizer.replay(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    {p['id']: p['item'] for p in res['placements']},
                    extra=copy.deepcopy(self.extra), seed_key=f'acc-standalone-{tier}',
                )
                self.assertTrue(rep['beatable'])
                self.assertEqual(rep['unreachable'], [])

        # Determinism check
        opts_norm = rando_options.validate(
            dict(rando_options.defaults(), **rando_options.standalone_forging_overrides()),
            supported_only=True,
        )
        res_a = full_randomizer.plan(
            self.world, opts_norm, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'acc-standalone-det', True, extra=copy.deepcopy(self.extra),
        )
        res_b = full_randomizer.plan(
            self.world, opts_norm, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
            'acc-standalone-det', True, extra=copy.deepcopy(self.extra),
        )
        self.assertEqual(res_a['placements'], res_b['placements'])

    def test_integrated_mode_varied_configs_and_rupee_reweighting(self):
        from oot_rando.randomizer import full_randomizer
        configs = [
            ('low-card', {'forging_cost_tier': 'low', 'forging_membership_card': True, 'item_pool_value': 'balanced'}),
            ('high-nocard', {'forging_cost_tier': 'high', 'forging_membership_card': False, 'item_pool_value': 'balanced'}),
            ('plentiful', {'forging_cost_tier': 'normal', 'forging_membership_card': True, 'item_pool_value': 'plentiful'}),
            ('minimal', {'forging_cost_tier': 'normal', 'forging_membership_card': True, 'item_pool_value': 'minimal'}),
            ('bags-only', {
                'forging_bag_upgrades': True, 'forging_scales': False, 'forging_core_items': False,
                'forging_fairy_spells': False, 'forging_elemental_arrows': False,
            }),
            ('scales-arrows', {
                'forging_bag_upgrades': False, 'forging_scales': True, 'forging_core_items': False,
                'forging_fairy_spells': False, 'forging_elemental_arrows': True,
            }),
        ]
        for label, extra_opts in configs:
            with self.subTest(config=label):
                opts = rando_options.validate(
                    dict(
                        rando_options.defaults(),
                        multi_piece_forging=True,
                        shuffle_chests=True,
                        shuffle_npc_gifts=False,
                        shuffle_great_fairies=False,
                        shuffle_quest_rewards=False,
                        shuffle_scrubs='off',
                        **extra_opts,
                    ),
                    supported_only=True,
                )
                self.assertFalse(rando_options.is_standalone_forging(opts))
                prep = full_randomizer.prepare(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'acc-int-{label}', True, extra=copy.deepcopy(self.extra),
                )
                res = full_randomizer.plan(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'acc-int-{label}', True, extra=copy.deepcopy(self.extra),
                )
                self._check_no_unsplit_leaks(opts, res, prep.base)

                # Inactive category components must NOT appear in placements
                active_comp_names = {c.name for c in forging.active_components(opts)}
                for p in res['placements']:
                    if forging.is_forging_component(p['item']):
                        self.assertIn(p['item'], active_comp_names)

                # Anti-dud rule: 1r and 5r Rupee duds are eliminated/reweighted in favor of >=20r Rupees
                counts = Counter(p['item'] for p in res['placements'])
                self.assertEqual(counts['Rupee (1)'], 0, label)
                self.assertEqual(counts['Rupees (5)'], 0, label)
                self.assertGreater(
                    counts['Rupees (20)'] + counts['Rupees (50)'] + counts['Rupees (200)'],
                    0,
                    label,
                )

                rep = full_randomizer.replay(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    {p['id']: p['item'] for p in res['placements']},
                    extra=copy.deepcopy(self.extra), seed_key=f'acc-int-{label}',
                )
                self.assertTrue(rep['beatable'])
                self.assertEqual(rep['unreachable'], [])

    def test_integrated_souls_and_languages_full_seeds(self):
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

        for soul_mode, expected_souls in (
            ('named', ('Soul (NPC:Medigoron)', 'Soul (NPC:Biggoron)', 'Soul (Lang:Goron)')),
            ('regional', ('Soul (NPC:Region:GoronCity)', 'Soul (NPC:Region:DeathMountainTrail)', 'Soul (Lang:Goron)')),
        ):
            with self.subTest(soul_mode=soul_mode):
                opts = rando_options.validate(
                    dict(
                        rando_options.defaults(),
                        multi_piece_forging=True,
                        shuffle_chests=True,
                        shuffle_npc_souls=soul_mode,
                        shuffle_languages='four',
                    ),
                    supported_only=True,
                )
                res = full_randomizer.plan(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'acc-soul-{soul_mode}', True, extra=copy.deepcopy(self.extra), npcs=npcs,
                )
                placed_items = {p['id']: p['item'] for p in res['placements']}
                placed_values = set(placed_items.values())
                for s in expected_souls:
                    self.assertIn(s, placed_values)
                rep = full_randomizer.plan(
                    self.world, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'acc-soul-{soul_mode}', True, forced=placed_items, extra=copy.deepcopy(self.extra), npcs=npcs,
                )
                self.assertTrue(rep['beatable'])
                self.assertEqual(rep['unreachable'], [])


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class ForgingPatchAndBinaryInvariantsAcceptanceTests(unittest.TestCase):
    @staticmethod
    def _m2_ready():
        return (
            importlib.util.find_spec('oot_rando.patching.forging_adapter') is not None
            and importlib.util.find_spec('oot_rando.patching.golden_scale_speed') is not None
        )

    def test_generated_romfs_patch_and_binary_invariants(self):
        if not self._m2_ready():
            self.skipTest('M2 forging patching modules not yet landed')

        from oot_rando.formats import byml_codec, msbt
        from oot_rando.formats.evfl_tools import parse_flow
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching import ap_mailbox, golden_scale_speed
        from oot_rando.patching.soul_adapter import GAMEDATA, RSDB_FILES, murmur3
        from oot_rando.randomizer import randomizer_core, verify

        def inputs(node):
            return {
                p['Name']: p
                for entries in node.get('Parameters', {}).get('Inputs', {}).values()
                for p in entries
            }

        def check_speed_graph(nodes, active, flag, multiplier):
            # The old three-axis rate setter writes signed direction, not scale.
            # It must never come back, even as the missing-item branch.
            names = [node.get('Name') for node in nodes]
            self.assertNotIn('ExecutePhysicsCctSetForwardAndSideAndVerticalSpeedRate', names)
            self.assertEqual(names.count('ExecutePhysicsCctSetForwardSpeedMps'), len(active))
            for parent, max_mps in active.items():
                with self.subTest(flag=flag, parent=parent):
                    selector = nodes[nodes[parent]['Plugs']['Child'][-1]['Node Index']]
                    self.assertEqual(selector['Node Type'], 'Element_BoolSelector')
                    query = nodes[inputs(selector)['Input']['Node Index']]
                    self.assertEqual(query['Name'], 'QueryGetNonStructGameDataBool')
                    self.assertEqual(inputs(query)['GameDataFullName']['Default Value'], flag)
                    branches = {plug['Name']: nodes[plug['Node Index']] for plug in selector['Plugs']['Child']}
                    self.assertEqual(set(branches), {'True', 'False'})
                    self.assertEqual(branches['False']['Name'], 'ExecuteGenericDummyAction')
                    setter = branches['True']
                    self.assertEqual(setter['Name'], 'ExecutePhysicsCctSetForwardSpeedMps')
                    clamp = nodes[inputs(setter)['SpeedMps']['Node Index']]
                    self.assertEqual(clamp['Name'], 'QueryMathClampUnderMax')
                    self.assertAlmostEqual(inputs(clamp)['Max']['Default Value'], max_mps, places=4)
                    multiply = nodes[inputs(clamp)['F32']['Node Index']]
                    self.assertEqual(multiply['Name'], 'QueryMathMulF32')
                    self.assertAlmostEqual(inputs(multiply)['InputB']['Default Value'], multiplier, places=4)
                    getter = nodes[inputs(multiply)['InputA']['Node Index']]
                    self.assertEqual(getter['Name'], 'QueryPhysicsCctGetForwardSpeedMps')

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'forging_seed'
            full_opts = dict(
                rando_options.defaults(),
                **rando_options.standalone_forging_overrides(),
                forging_membership_card=True,
            )
            settings = randomizer_core.Settings(
                seed='FORGE-ACC-01',
                randomize_chests=False,
                open_forest=True,
                categories=dict.fromkeys(randomizer_core.CATEGORIES, False),
                full=full_opts,
            )
            manifest = randomizer_core.generate(NUP, out, settings)
            self.assertEqual(manifest['patch_revision'], randomizer_core.PATCH_REVISION)

            # Independent output_invariants + full verify
            nup = Nup(NUP)
            try:
                dic = dictionaries(nup)
                members = effective_members(nup)
                inv = verify.output_invariants(nup, members, out, dic)
                self.assertGreater(inv['new_resources'], 0)
                gold_pack_path = out / 'romfs' / golden_scale_speed.GOLD_SCALE_PACK
                gold_pack_raw = (
                    decompress(gold_pack_path.read_bytes(), dic)
                    if gold_pack_path.is_file()
                    else decompress(nup.read(members[golden_scale_speed.GOLD_SCALE_PACK]), dic)
                )
            finally:
                nup.stream.close()
            vreport = verify.verify(NUP, out)
            self.assertTrue(vreport['beatable'])
            self.assertAlmostEqual(golden_scale_speed.check_gold_scale_dive_depth(gold_pack_raw), 9.0, places=4)

            romfs = out / 'romfs'

            # 1. Golden Scale accelerates forward only while moving, diving or dashing.
            for pack_name in ('Player_Base.pack.zs', 'Player_Adult.pack.zs', 'Player_Child.pack.zs'):
                with self.subTest(pack=pack_name):
                    pack_path = romfs / 'Pack' / 'Actor' / pack_name
                    self.assertTrue(pack_path.is_file())
                    pack_files = sarc(decompress(pack_path.read_bytes(), dic))
                    swim_raw = pack_files['AI/Player.action.swim.module.ainb']
                    swim_nodes = ap_mailbox.ainb.AINB.from_binary(swim_raw).as_dict()['Nodes']
                    check_speed_graph(swim_nodes, {4: 5.0, 14: 5.0, 22: 7.5}, 'IsGet.Item_Scale_Gold', 1.5)

            # 2. Adult Bunny Hood walk speed boost ONLY in Player_Adult.pack.zs.
            adult_files = sarc(decompress((romfs / 'Pack' / 'Actor' / 'Player_Adult.pack.zs').read_bytes(), dic))
            walk_raw = adult_files['AI/Player.action.walk.module.ainb']
            walk_nodes = ap_mailbox.ainb.AINB.from_binary(walk_raw).as_dict()['Nodes']
            check_speed_graph(walk_nodes, {1: 7.5}, 'RandoCraft.adult_bunny_hood', 1.18)

            for non_adult in ('Player_Child.pack.zs', 'Player_Base.pack.zs'):
                na_files = sarc(decompress((romfs / 'Pack' / 'Actor' / non_adult).read_bytes(), dic))
                if 'AI/Player.action.walk.module.ainb' in na_files:
                    na_walk = ap_mailbox.ainb.AINB.from_binary(na_files['AI/Player.action.walk.module.ainb']).as_dict()
                    self.assertFalse(any(
                        inputs(n).get('GameDataFullName', {}).get('Default Value') == 'RandoCraft.adult_bunny_hood'
                        for n in na_walk['Nodes']
                    ), non_adult)

            # 3. RSDB PouchActorInfo AdultEquipment for Bunny Hood + GameData registration
            pouch_rows = {
                r['__RowId']: r
                for r in byml_codec.load(decompress((romfs / RSDB_FILES['PouchActorInfo']).read_bytes(), dic))['root']
            }
            for actor_id in ('Item_Mask_Bunny', 'Shop_Mask_Bunny', 'Armor_Child_Mask_Bunny'):
                self.assertIn('AdultEquipment', pouch_rows[actor_id], actor_id)

            gd_root = byml_codec.load(decompress((romfs / GAMEDATA).read_bytes(), dic))['root']['Data']
            gd_bools = {int(e['Hash']) for e in gd_root['Bool'] if e.get('SaveFileIndex') == 0}
            gd_ints = {int(e['Hash']) for e in gd_root['Int'] if e.get('SaveFileIndex') == 0}
            for c in forging.COMPONENTS:
                self.assertIn(murmur3(f'IsGet.{c.actor}'), gd_bools, c.actor)
                self.assertIn(murmur3(f'PouchData.{c.actor}.StockNum'), gd_ints, c.actor)
            for r in forging.RECIPES:
                self.assertIn(murmur3(f'RandoCraft.{r.id}'), gd_bools, r.id)

            # 4. Item_ClaimCheck -> "Biggoron Membership Card" MSBT & EVFL smithy hooks
            mal_files = sorted((romfs / 'Mals').glob('*.Product.110.sarc.zs'))
            self.assertTrue(mal_files)
            found_membership_msbt = False
            for mal_path in mal_files:
                mal_sarc = sarc(decompress(mal_path.read_bytes(), dic))
                if 'ActorMsg/PouchContent.msbt' in mal_sarc:
                    entries = msbt.read_messages(mal_sarc['ActorMsg/PouchContent.msbt'])
                    if any(
                        b'Biggoron Membership Card' in (v if isinstance(v, (bytes, bytearray)) else str(v).encode('utf-8'))
                        for v in entries.values()
                    ):
                        found_membership_msbt = True
                        break
            self.assertTrue(found_membership_msbt, 'Biggoron Membership Card caption missing from PouchContent.msbt')

            for flow_name in ('Npc_Goron_Medigoron_Child', 'Npc_Goron_Medigoron_Adult', 'Npc_Goron_Biggoron_Adult'):
                flow_paths = sorted((romfs / 'Event' / 'EventFlow').glob(f'{flow_name}*.bfevfl.zs'))
                self.assertTrue(flow_paths, flow_name)
                for flow_path in flow_paths:
                    flow = parse_flow(decompress(flow_path.read_bytes(), dic))
                    gd_refs = {
                        dict(ev.data.params.data).get('GameDataName')
                        for ev in flow.flowchart.events
                        if getattr(ev.data, 'params', None) is not None
                    }
                    self.assertTrue(any(isinstance(x, str) and x.startswith('RandoCraft.') for x in gd_refs), flow_path.name)
                    if flow_name == 'Npc_Goron_Biggoron_Adult':
                        # Ensure Claim Check is never removed from Pouch
                        removals = [
                            dict(ev.data.params.data)
                            for ev in flow.flowchart.events
                            if getattr(ev.data, 'params', None) is not None
                            and dict(ev.data.params.data).get('Actor') == 'Item_ClaimCheck'
                            and int(dict(ev.data.params.data).get('Num', 0)) < 0
                        ]
                        self.assertEqual(removals, [], 'Item_ClaimCheck must remain persistent and never be consumed')


class ForgingTrackerUiBridgeAcceptanceTests(unittest.TestCase):
    def test_auto_tracker_sanitize_seed_graph_preserves_forging_nodes(self):
        import inspect
        from oot_rando.tracker import auto_tracker

        src = inspect.getsource(auto_tracker._sanitize_seed_graph)
        if 'Craft|' not in src and 'Item_Part_' not in src and 'is_forging' not in src:
            self.skipTest('M3 auto_tracker._sanitize_seed_graph forging support not yet landed')

        wdata = World()
        graph = {
            'exits': [
                ['Kokiri Forest', 'Lost Woods', ['Item_Part_SilverScA', 'Silver Scale']],
            ],
            'locations': {
                'Craft|silver_scale': ['Tarnished Silver Scale', 'Polished Fin Backing'],
                'Craft|golden_scale': ['Gilded Scale Plate', 'Zora River Pearl', 'Abyssal Buoyancy Core', 'Claim Check'],
            },
            'virtual': {
                'Craft|silver_scale': ['Craft|silver_scale'],
                'Remake|test': ['Item_Part_SilverScA'],
            },
        }
        exits, clean_locs, clean_virtual = auto_tracker._sanitize_seed_graph(wdata, graph, set())
        self.assertIn('Item_Part_SilverScA', exits[('Kokiri Forest', 'Lost Woods')])
        self.assertIn('Craft|silver_scale', clean_locs)
        self.assertIn('Craft|golden_scale', clean_locs)
        self.assertIn('Craft|silver_scale', clean_virtual)

    def test_forging_ui_options_pass_start_options_invariants(self):
        from oot_rando.gui import randomizer_gui as g

        if not all(name in g.HIDDEN_OPTIONS for name in FORGING_OPTION_NAMES):
            self.skipTest('M3 Forging UI options registration not yet landed')

        try:
            from test_start_options import GuiSourceTests
        except ImportError:
            from tests.test_start_options import GuiSourceTests
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(GuiSourceTests)
        result = unittest.TestResult()
        suite.run(result)
        self.assertTrue(result.wasSuccessful(), f'GuiSourceTests failed: {result.failures + result.errors}')

        # Verify Forging tab exists in Qt sidebar & page module
        import inspect
        from oot_rando.gui_qt import main_window, sidebar
        self.assertIn('elif k == "forging":', inspect.getsource(sidebar._NavGlyph.paintEvent))
        self.assertIn('"forging"', inspect.getsource(main_window))
        self.assertIsNotNone(importlib.util.find_spec('oot_rando.gui_qt.forging_page_qt'))

    def test_forging_overlay_summary_and_resolve_progress(self):
        from oot_rando.tracker import auto_tracker, game_overlay

        opts = {
            'multi_piece_forging': True,
            'forging_cost_tier': 'high',
            'forging_membership_card': True,
        }
        # 1. Ready-now (silver_scale: 180r -> Child Wallet), Ready-but-waiting (golden_scale: 800r -> needs Giant Wallet + Membership Card),
        #    In-progress Medigoron (bow_1: 1/3) & Biggoron (hammer: 1/3), Forged (stick_2).
        counts = {
            'Tarnished Silver Scale': 1,
            'Polished Fin Backing': 1,
            'River Shell Core': 1,
            'Gilded Scale Plate': 1,
            'Zora River Pearl': 1,
            'Abyssal Buoyancy Core': 1,
            'Progressive Scale': 1,
            'Heartwood Bow Stave': 1,
            'Goron Meteorite Head': 1,
            'Progressive Wallet': 1,
            'RandoCraft.stick_2': 1,
        }
        summary = game_overlay.forging_overlay_summary(counts, tracked=(), options=opts)
        self.assertTrue(summary['enabled'])
        self.assertEqual(summary['crafted_recipes'], ['stick_2'])
        self.assertEqual(summary['crafted_count'], 1)
        self.assertEqual(summary['ready_now_count'], 1)
        self.assertEqual(summary['waiting_ready_count'], 1)

        ready_by_id = {r['id']: r for r in summary['ready_to_forge']}
        self.assertTrue(ready_by_id['silver_scale']['ready_now'])
        self.assertEqual(ready_by_id['silver_scale']['waiting_reasons'], [])
        self.assertFalse(ready_by_id['golden_scale']['ready_now'])
        self.assertIn("Giant's Wallet (1000)", ready_by_id['golden_scale']['waiting_reasons'])
        self.assertIn('Membership Card', ready_by_id['golden_scale']['waiting_reasons'])

        in_med = {r['id']: r for r in summary['in_progress']['medigoron']}
        in_big = {r['id']: r for r in summary['in_progress']['biggoron']}
        self.assertEqual((in_med['bow_1']['owned_count'], in_med['bow_1']['total_count']), (1, 3))
        self.assertEqual([c['owned'] for c in in_med['bow_1']['components']], [True, False, False])
        self.assertEqual((in_big['hammer']['owned_count'], in_big['hammer']['total_count']), (1, 3))
        self.assertEqual([c['owned'] for c in in_big['hammer']['components']], [True, False, False])

        # 2. Snapshot decoding via resolve_forging_progress (save/RAM hashes for Item_Part_* and RandoCraft.*)
        stick_rec = forging.RECIPES_BY_ID['stick_2']
        bomb1_a = forging.COMPONENTS_BY_ACTOR['Item_Part_BombBag1A']
        bomb1_b = forging.COMPONENTS_BY_ACTOR['Item_Part_BombBag1B']
        bomb1_c = forging.COMPONENTS_BY_ACTOR['Item_Part_BombBag1C']
        snap = {
            'bool': {auto_tracker._FORGING_CRAFT_HASHES[stick_rec]: True},
            'int': {
                auto_tracker._FORGING_STOCK_HASHES[bomb1_a]: 1,
                auto_tracker._FORGING_STOCK_HASHES[bomb1_b]: 1,
                auto_tracker._FORGING_STOCK_HASHES[bomb1_c]: 1,
            },
        }
        prog = auto_tracker.resolve_forging_progress(
            snapshot=snap,
            options={'multi_piece_forging': True, 'forging_cost_tier': 'normal', 'forging_membership_card': True},
            counts={'Rupees': 120},
        )
        self.assertTrue(prog['enabled'])
        self.assertEqual(prog['crafted_recipes'], ['stick_2'])
        self.assertEqual(
            prog['held_components'],
            {'Dodongo Hide Pouch': 1, 'Sulfur Igniter': 1, 'Braided Fuse Cord': 1},
        )
        self.assertEqual([r['id'] for r in prog['ready_to_forge']], ['bomb_bag_1'])
        self.assertTrue(prog['ready_to_forge'][0]['ready_now'])

    def test_offscreen_qt_smithing_hud_window_tracker_tab_and_options(self):
        from unittest.mock import patch

        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from oot_rando.gui_qt import state as qt_state
        from oot_rando.gui_qt.game_overlay_qt import QtSmithingHud
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.theme_qt import FontsQt
        from oot_rando.gui_qt.tracker_page_qt import SmithingTrackerWindow, TrackerPageQt
        from oot_rando.tracker import game_overlay

        app = QApplication.instance() or QApplication(['test'])
        _ = app

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with patch.object(qt_state, 'STATE', tmp_dir):
                state = qt_state.QtAppState()
                self.assertTrue(state.hud_show_smithing)
                fonts = FontsQt()

                summary = game_overlay.forging_overlay_summary(
                    {
                        'Tarnished Silver Scale': 1,
                        'Polished Fin Backing': 1,
                        'River Shell Core': 1,
                        'Goron Meteorite Head': 1,
                        'RandoCraft.stick_2': 1,
                    },
                    tracked=(),
                    options={'multi_piece_forging': True, 'forging_cost_tier': 'normal', 'forging_membership_card': True},
                )

                # QtSmithingHud offscreen render
                hud = QtSmithingHud(state, fonts, position_file=tmp_dir / 'smithing_pos.json')
                hud.update_model({'forging': summary}, live_active=True)
                hud.canvas.repaint()
                hud.close()

                # SmithingTrackerWindow offscreen render
                win = SmithingTrackerWindow(state=state, fonts=fonts)
                win.update_summary(summary)
                self.assertGreater(win.tree.topLevelItemCount(), 0)
                self.assertIn('Ready', win.ready_banner_lbl.text())
                win.close()

                # TrackerPageQt 'smithing' sub-tab
                page = TrackerPageQt(state, fonts, on_open_setup=lambda: None)
                self.assertIn('smithing', page.view_switch._buttons)
                page.set_tracker_view('smithing')
                self.assertIs(page._views_stack.currentWidget(), page.smithing_tree)
                page.close()

                # OverlayOptionsDialog hud_show_smithing toggle
                dlg = OverlayOptionsDialog(state, fonts)
                self.assertTrue(dlg.smithing_hud_cb.isChecked())
                dlg.smithing_hud_cb.setChecked(False)
                self.assertFalse(state.hud_show_smithing)
                dlg.smithing_hud_cb.setChecked(True)
                self.assertTrue(state.hud_show_smithing)
                dlg.close()

    def test_impshot_bridge_forging_overview_payload_and_drawer(self):
        import json
        import sys
        import types
        from unittest.mock import patch

        impshot_bridge_dir = Path('/run/media/araragi/Storage 2/ImpShot-Launcher/bridge')
        if not impshot_bridge_dir.is_dir():
            self.skipTest('ImpShot-Launcher bridge directory not present')

        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QFrame, QLabel

        app = QApplication.instance() or QApplication(['test'])
        _ = app

        bridge_str = str(impshot_bridge_dir)
        added = bridge_str not in sys.path
        if added:
            sys.path.insert(0, bridge_str)
        try:
            import impshot_bridge as ib
            import impshot_fullscreen_drawer as drawer_mod
            import impshot_tabs_backend as tb
            from oot_rando.tracker import auto_tracker

            with tempfile.TemporaryDirectory() as tmp:
                prof = Path(tmp) / 'profile'
                prof.mkdir(parents=True)
                (prof / 'profile.json').write_text(
                    json.dumps({'name': 'AcceptTest', 'color': '#7CC242', 'start_slot': 'slot_00'}),
                    encoding='utf-8',
                )

                # 1. forging_overview & HIDDEN_OPTIONS isolation from 'qol'
                schema = tb.rando_schema(prof, active_group='qol')
                ov = schema['forging_overview']
                self.assertEqual(ov['mode'], 'off')
                self.assertEqual(len(ov['recipes']), 30)
                qol_names = {opt['name'] for opt in schema.get('options', ())}
                self.assertEqual(qol_names & set(FORGING_OPTION_NAMES), set())

                # 2. set-forging-standalone bridge action
                res_sa = tb.dispatch_tab_op('set-forging-standalone', prof, {})
                self.assertEqual(res_sa['data']['forging_overview']['mode'], 'standalone')
                self.assertEqual(res_sa['data']['forging_overview']['active_recipes'], 30)

                # 3. build_smithing_tracker_payload
                stick_rec = forging.RECIPES_BY_ID['stick_2']
                bomb1_a = forging.COMPONENTS_BY_ACTOR['Item_Part_BombBag1A']
                bomb1_b = forging.COMPONENTS_BY_ACTOR['Item_Part_BombBag1B']
                bomb1_c = forging.COMPONENTS_BY_ACTOR['Item_Part_BombBag1C']
                gold_a = forging.COMPONENTS_BY_ACTOR['Item_Part_GoldScA']
                snap = {
                    'bool': {auto_tracker._FORGING_CRAFT_HASHES[stick_rec]: True},
                    'int': {
                        auto_tracker._FORGING_STOCK_HASHES[bomb1_a]: 1,
                        auto_tracker._FORGING_STOCK_HASHES[bomb1_b]: 1,
                        auto_tracker._FORGING_STOCK_HASHES[bomb1_c]: 1,
                        auto_tracker._FORGING_STOCK_HASHES[gold_a]: 1,
                    },
                }
                fg_payload = ib.build_smithing_tracker_payload(
                    snap,
                    options={'multi_piece_forging': True, 'forging_cost_tier': 'normal', 'forging_membership_card': True},
                    counts={'Rupees': 120},
                )
                self.assertTrue(fg_payload['enabled'])
                self.assertEqual([r['id'] for r in fg_payload['forged_list']], ['stick_2'])
                self.assertEqual([r['id'] for r in fg_payload['ready_list']], ['bomb_bag_1'])
                big_map = {r['id']: r for r in fg_payload['in_progress_biggoron']}
                self.assertIn('golden_scale', big_map)
                self.assertIn('✔ Gilded Scale Plate', big_map['golden_scale']['components_text'])
                self.assertIn('○ Zora River Pearl', big_map['golden_scale']['components_text'])

                # 4. FullscreenTrackerDrawer Smithing view
                with patch.object(
                    drawer_mod,
                    '_create_fullscreen_monitor',
                    return_value=types.SimpleNamespace(fullscreen=False, stop=lambda: None),
                ):
                    dr = drawer_mod.FullscreenTrackerDrawer(prof)
                    try:
                        dr.sync_forging_payload(fg_payload)
                        dr.set_active_tab('smithing')
                        self.assertEqual(dr.title_lbl.text(), 'Smithing Tracker')
                        pills = [p for p in dr.list_host.findChildren(QFrame) if p.property('recipe_id')]
                        self.assertEqual(len(pills), 30)
                        pill_by_id = {str(p.property('recipe_id') or ''): p for p in pills}
                        self.assertIn('bomb_bag_1', pill_by_id)
                        self.assertEqual(pill_by_id['bomb_bag_1'].property('status'), 'ready')
                        self.assertIn('Bomb Bag (Tier 1)', pill_by_id['bomb_bag_1'].toolTip())
                        self.assertEqual(pill_by_id['stick_2'].property('status'), 'forged')
                        labels_text = ' '.join(lbl.text() for lbl in dr.list_host.findChildren(QLabel))
                        self.assertIn('←', labels_text)
                        self.assertIn('+', labels_text)
                        self.assertNotIn('READY TO FORGE', labels_text)
                        self.assertNotIn('Bomb Bag (Tier 1)', labels_text)
                    finally:
                        dr.stop()
        finally:
            if added and bridge_str in sys.path:
                sys.path.remove(bridge_str)


if __name__ == '__main__':
    unittest.main()
