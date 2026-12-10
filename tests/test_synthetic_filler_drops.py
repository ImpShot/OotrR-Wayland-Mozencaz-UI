"""Tests for the 6-step synthetic filler drop logic block, Small/Large Magic Jars,
extra Ice Traps, and ``Item_Rando_Nothing``."""
import _src_path  # noqa: F401
from collections import Counter
import hashlib
import os
import tempfile
import unittest

from oot_rando.catalog import traps as trap_cat
from oot_rando.catalog.filler_drops import (
    ADULT_AMMO_TYPES,
    ARROW_BUNDLES,
    CHILD_AMMO,
    LARGE_MAGIC_JAR,
    NOTHING_ACTOR,
    NOTHING_ITEM,
    SHARED_AMMO,
    SMALL_MAGIC_JAR,
    roll_synthetic_filler_item,
)
from oot_rando.game.item_forms import can_take
from oot_rando.game.remake_world import actor_item, item_actor
from oot_rando.game.tracking_metadata import reward_label
from oot_rando.logic import rando_options
from oot_rando.randomizer.full_randomizer import DetRandom

NUP = os.environ.get('OOT_NUP')


class SyntheticFillerRollUnitTests(unittest.TestCase):
    def test_actor_and_label_mappings(self):
        self.assertEqual(item_actor(SMALL_MAGIC_JAR, 'KokiriForest'), 'Obj_MagicJar_Small')
        self.assertEqual(actor_item('Obj_MagicJar_Small', 'KokiriForest'), SMALL_MAGIC_JAR)
        self.assertEqual(reward_label(SMALL_MAGIC_JAR), 'Small Magic Jar')

        self.assertEqual(item_actor(LARGE_MAGIC_JAR, 'KokiriForest'), 'Tbox_MagicJar_Large')
        self.assertEqual(reward_label(LARGE_MAGIC_JAR), 'Large Magic Jar')

        self.assertEqual(item_actor(NOTHING_ITEM, 'KokiriForest'), NOTHING_ACTOR)
        self.assertEqual(actor_item(NOTHING_ACTOR, 'KokiriForest'), NOTHING_ITEM)
        self.assertEqual(reward_label(NOTHING_ITEM), 'Nothing')
        for form in ('chest', 'world', 'shop', 'event'):
            self.assertTrue(can_take(NOTHING_ACTOR, form), form)
            self.assertTrue(can_take('Obj_MagicJar_Small', form), form)

    def test_extra_trap_actors_round_trip_without_touching_base_limits(self):
        from oot_rando.catalog.souls import MAX_ACTOR_NAME

        actors = {trap_cat.trap_actor(trap_cat.trap_item(item)) for item in trap_cat.ALL_TRAPPED}
        actors.update(trap_cat.trap_actor(trap_cat.trap_item(item, 2)) for item in trap_cat.TRAPPED)
        for item in trap_cat.ALL_TRAPPED:
            for index in range(1, trap_cat.MAX_EXTRA_COPIES + 1):
                extra = trap_cat.extra_trap_item(item, index)
                actor = trap_cat.trap_actor(extra)
                self.assertLessEqual(len(actor), MAX_ACTOR_NAME, actor)
                self.assertNotIn(actor, actors)
                actors.add(actor)
                self.assertEqual(trap_cat.actor_trap(actor), extra)
                self.assertEqual(trap_cat.trapped_item(extra), item)
                self.assertEqual(trap_cat.model_actor(extra), trap_cat.ALL_TRAPPED[item][1])
        self.assertEqual(trap_cat.trap_actor(trap_cat.extra_trap_item('Shadow Medallion')), 'Item_Trap_X1_ShadowMed')
        self.assertEqual(trap_cat.trap_actor(trap_cat.trap_item('Shadow Medallion')), 'Item_Trap_ShadowMedallion')
        self.assertEqual(trap_cat.trap_actor(trap_cat.extra_trap_item('Shadow Medallion', 42)), 'Item_Trap_X42_ShadowMed')
        self.assertEqual(trap_cat.actor_trap('Item_Trap_X1_MirrorShield'), trap_cat.extra_trap_item('Mirror Shield'))
        self.assertEqual(trap_cat.actor_trap('Item_Trap_X99_MirrorSh'), trap_cat.extra_trap_item('Mirror Shield', 99))
        self.assertFalse(trap_cat.is_trap_actor('Item_Trap_X1_ShadowMedallion'))

    def test_six_step_distribution_and_invariants_traps_off(self):
        rng = DetRandom(hashlib.sha256(b'dist-traps-off').digest())
        n = 80_000
        counts = Counter(
            roll_synthetic_filler_item(rng, ice_traps_enabled=False, age='child', form='world')
            for _ in range(n)
        )
        # Never rolls Green Rupee, Ice Trap, Adult Arrows, or progression Bombchus.
        self.assertEqual(counts['Rupee (1)'], 0)
        self.assertFalse([k for k in counts if trap_cat.is_trap_item(k)])
        self.assertFalse([k for k in counts if k.startswith(('Arrows', 'Bombchus'))])

        # Step 6: ~0.5% Nothing (400 expected out of 80,000)
        self.assertAlmostEqual(counts[NOTHING_ITEM] / n, 0.005, delta=0.0015)

        non_nothing = n - counts[NOTHING_ITEM]
        rupees = sum(counts[k] for k in ('Rupees (5)', 'Rupees (20)', 'Rupees (50)', 'Rupees (200)'))
        self.assertAlmostEqual(rupees / non_nothing, 0.25, delta=0.008)
        self.assertAlmostEqual(counts['Rupees (20)'] / rupees, 0.10, delta=0.012)
        # Child checks gate Gold Rupees (200) to Adult logic, upgrading the 0.5% Gold slice to Purple (50).
        self.assertEqual(counts['Rupees (200)'], 0)
        self.assertAlmostEqual(counts['Rupees (50)'] / rupees, 0.055, delta=0.009)
        self.assertAlmostEqual(counts['Rupees (5)'] / rupees, 0.845, delta=0.015)

        # Adult checks receive the 0.5% Gold Rupee (200) tier normally.
        adult_rng = DetRandom(hashlib.sha256(b'dist-traps-off-adult-rupees').digest())
        adult_counts = Counter(
            roll_synthetic_filler_item(adult_rng, ice_traps_enabled=False, age='adult', form='world')
            for _ in range(n)
        )
        adult_rupees = sum(adult_counts[k] for k in ('Rupees (5)', 'Rupees (20)', 'Rupees (50)', 'Rupees (200)'))
        self.assertAlmostEqual(adult_counts['Rupees (200)'] / adult_rupees, 0.005, delta=0.003)
        self.assertAlmostEqual(adult_counts['Rupees (50)'] / adult_rupees, 0.05, delta=0.009)

        # Step 3: 32% of 75% = 24.0% Recovery Heart
        self.assertAlmostEqual(counts['Recovery Heart'] / non_nothing, 0.24, delta=0.008)

        # Step 4: 40% of 51% = 20.4% Magic Jar, split 50/50 Small vs Large (10.2% each)
        self.assertAlmostEqual(counts[SMALL_MAGIC_JAR] / non_nothing, 0.102, delta=0.006)
        self.assertAlmostEqual(counts[LARGE_MAGIC_JAR] / non_nothing, 0.102, delta=0.006)

        # Step 5 (Child): equal 1/4 share across Child ammo (30.6% / 4 = 7.65% each)
        for ammo in CHILD_AMMO:
            self.assertAlmostEqual(counts[ammo] / non_nothing, 0.306 / 4, delta=0.006, msg=ammo)

    def test_step_one_ice_trap_rate_and_short_circuit(self):
        rng = DetRandom(hashlib.sha256(b'dist-traps-on').digest())
        n = 40_000
        traps = 0
        for _ in range(n):
            item = roll_synthetic_filler_item(
                rng,
                ice_traps_enabled=True,
                age='adult',
                form='world',
                next_trap_fn=lambda _r: 'Trap: Bow (Extra #1)',
            )
            if trap_cat.is_trap_item(item):
                traps += 1
        # Exact 1 in 20 (5.0%) rate, never reduced by Step 6's 0.5% Nothing roll
        self.assertAlmostEqual(traps / n, 0.05, delta=0.005)

    def test_age_appropriate_and_shop_ammo_selection(self):
        rng = DetRandom(hashlib.sha256(b'age-ammo').digest())
        adult_counts = Counter(
            roll_synthetic_filler_item(rng, ice_traps_enabled=False, age='adult', form='world')
            for _ in range(40_000)
        )
        self.assertEqual(adult_counts['Deku Seeds (30)'], 0)
        self.assertEqual(adult_counts['Deku Stick (1)'], 0)
        self.assertEqual(adult_counts['Rupee (1)'], 0)
        arrows_total = sum(adult_counts[b] for b in ARROW_BUNDLES)
        self.assertGreater(arrows_total, 1500)
        self.assertAlmostEqual(arrows_total, adult_counts['Bombs (5)'], delta=350)
        self.assertAlmostEqual(arrows_total, adult_counts['Deku Nuts (5)'], delta=350)
        self.assertEqual(len(ADULT_AMMO_TYPES), 3)

        shared_counts = Counter(
            roll_synthetic_filler_item(rng, ice_traps_enabled=False, age=None, form='world')
            for _ in range(20_000)
        )
        for forbidden in ('Deku Seeds (30)', 'Deku Stick (1)', *ARROW_BUNDLES):
            self.assertEqual(shared_counts[forbidden], 0, forbidden)
        for shared_ammo in SHARED_AMMO:
            self.assertGreater(shared_counts[shared_ammo], 1000)

        for age in ('child', 'adult', None):
            for _ in range(2_000):
                rolled = roll_synthetic_filler_item(rng, ice_traps_enabled=False, age=age, form='shop')
                self.assertTrue(can_take(item_actor(rolled, 'Market'), 'shop'), (age, rolled))


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class SyntheticFillerSeedIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_fixture import scan_world
        from oot_rando.logic.world import World

        cls.data = World()
        _, cls.groups, cls.enemies, cls.extra = scan_world()

    def test_everything_preset_eliminates_synthetic_green_rupee_flood_and_verifies(self):
        from oot_rando.randomizer import full_randomizer
        from oot_rando.randomizer.randomizer_core import Settings, generate
        from oot_rando.randomizer.verify import verify

        everything_opts = dict(
            rando_options.defaults(),
            **rando_options.PRESETS['everything']['values'],
            fake_item_traps='some',
        )
        result = full_randomizer.plan(
            self.data,
            everything_opts,
            self.groups,
            self.enemies,
            '532fa98f7824d8b1',
            True,
            extra=self.extra,
        )
        counts = Counter(p['item'] for p in result['placements'])
        # Only genuine vanilla Green Rupees remain (<= 129 out of 1,238 checks, vs 661 before!).
        self.assertLessEqual(counts['Rupee (1)'], 129)
        self.assertGreater(counts['Recovery Heart'], 80)
        self.assertGreater(counts[SMALL_MAGIC_JAR], 15)
        self.assertGreater(counts[LARGE_MAGIC_JAR], 15)
        extra_traps = [p['item'] for p in result['placements'] if '(Extra #' in p['item']]
        self.assertGreaterEqual(len(extra_traps), 10)

        # Verify age-appropriate ammo on synthetic source entries (before is None).
        from oot_rando.game.remake_world import source_age
        for p in result['placements']:
            entry = result['matches'][p['id']]
            if entry.get('before') is not None:
                continue
            age = source_age(entry.get('variants', ()))
            if age == 'child':
                self.assertFalse(p['item'].startswith('Arrows ('), (p['id'], p['item']))
            elif age == 'adult':
                self.assertNotIn(p['item'], ('Deku Seeds (30)', 'Deku Stick (1)'), (p['id'], p['item']))

        # Full end-to-end mod generation + static verify() including Nothing, Small Magic Jar & Extra Traps.
        compact_opts = dict(
            rando_options.defaults(),
            shuffle_chests=True,
            shuffle_pots='all',
            shuffle_rocks=True,
            shopsanity='4',
            shuffle_smallkeys='keysanity',
            key_rings='all',
            fake_item_traps='some',
        )
        # Choose a seed key that rolls at least one Remake: Nothing so Item_Rando_Nothing is verified too.
        chosen_seed = 'synthetic-filler-verify-0'
        for idx in range(25):
            cand = f'synthetic-filler-verify-{idx}'
            s_try = Settings(seed=cand, randomize_chests=False, open_forest=True, full=compact_opts)
            from oot_rando.randomizer.randomizer_core import settings_identity
            res_try = full_randomizer.plan(
                self.data, s_try.full, self.groups, self.enemies, settings_identity(s_try), True, extra=self.extra
            )
            c_try = Counter(p['item'] for p in res_try['placements'])
            if c_try[NOTHING_ITEM] > 0 and c_try[SMALL_MAGIC_JAR] > 0 and any('(Extra #' in k for k in c_try):
                chosen_seed = cand
                break

        settings = Settings(seed=chosen_seed, randomize_chests=False, open_forest=True, full=compact_opts)
        with tempfile.TemporaryDirectory(prefix='ootr-syn-filler-') as tmp:
            out_dir = os.path.join(tmp, 'seed')
            generate(NUP, out_dir, settings)
            rep = verify(NUP, out_dir)
            self.assertTrue(rep['beatable'])
            self.assertEqual(rep['unreachable_logic_locations'], [])

    def test_shuffled_songs_with_starting_song_allows_filler_in_surplus_song_slot(self):
        from oot_rando.randomizer import full_randomizer

        opts = dict(
            rando_options.defaults(),
            shuffle_chests=True,
            shuffle_song_items='shuffled',
            start_inventory_from_pool={'Eponas Song': 1},
        )
        c = full_randomizer.prepare(self.data, opts, self.groups, self.enemies, 'surplus-song-check', True, extra=self.extra)
        res = full_randomizer.plan(self.data, opts, self.groups, self.enemies, 'surplus-song-check', True, extra=self.extra)
        for p in res['placements']:
            self.assertTrue(c.allowed(p['item'], p['id']), (p['id'], p['item']))


if __name__ == '__main__':
    unittest.main()
