"""Tests for the Multi-Piece Smithy Forging catalog, options, and AP registration."""
import _src_path  # noqa: F401
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from oot_rando.archipelago import apworld_build, bridge
from oot_rando.catalog import forging
from oot_rando.game.remake_world import actor_item, item_actor
from oot_rando.logic import rando_options
from oot_rando.patching import progressive

NUP = os.environ.get('OOT_NUP')


class ForgingCatalogTests(unittest.TestCase):
    def test_recipe_and_component_counts_and_uniqueness(self):
        self.assertEqual(len(forging.RECIPES), 30)
        self.assertEqual(len(forging.COMPONENTS), 84)
        for r in forging.RECIPES:
            expected_parts = 1 if r.id in forging.BOW_SOCKET_RECIPE_IDS else 3
            self.assertEqual(len(r.parts), expected_parts, r.id)
            if r.id in forging.BOW_SOCKET_RECIPE_IDS:
                self.assertEqual(r.prereq, ('Bow', 1), r.id)
                self.assertEqual(r.prereq_actor, 'Weapon_Range_Bow', r.id)
        recipe_ids = [r.id for r in forging.RECIPES]
        self.assertEqual(len(recipe_ids), len(set(recipe_ids)))
        comp_names = [c.name for c in forging.COMPONENTS]
        comp_actors = [c.actor for c in forging.COMPONENTS]
        self.assertEqual(len(comp_names), len(set(comp_names)))
        self.assertEqual(len(comp_actors), len(set(comp_actors)))
        for c in forging.COMPONENTS:
            self.assertTrue(c.actor.startswith('Item_Part_'), c.actor)
            self.assertLessEqual(len(c.actor), forging.MAX_ACTOR_NAME, c.actor)
            self.assertRegex(c.actor, r'^[A-Za-z0-9_]+$')
            self.assertEqual(forging.component_by_name(c.name), c)
            self.assertEqual(forging.component_by_actor(c.actor), c)

    def test_category_breakdown(self):
        counts = {}
        for r in forging.RECIPES:
            counts[r.category] = counts.get(r.category, 0) + 1
        self.assertEqual(counts, {
            'forging_bag_upgrades': 10,
            'forging_scales': 2,
            'forging_core_items': 12,
            'forging_fairy_spells': 3,
            'forging_elemental_arrows': 3,
        })
        bunny = forging.recipe_by_id('adult_bunny_hood')
        self.assertIsNotNone(bunny)
        self.assertTrue(bunny.additive)
        self.assertEqual(bunny.smithy, 'biggoron')
        self.assertEqual(bunny.output_actor, 'Item_Mask_Bunny')
        self.assertEqual(bunny.component_actors, ('Item_Part_BunnyA', 'Item_Part_BunnyB', 'Item_Part_BunnyC'))

        from oot_rando.paths import resource
        from oot_rando.tracker import game_overlay
        icons_dir = resource('gui', 'icons')
        for r in forging.RECIPES:
            cands = game_overlay.forging_recipe_icons(r.id)
            self.assertTrue(any((icons_dir / f'{tok}.png').is_file() for tok in cands), (r.id, cands))
        for c in forging.COMPONENTS:
            tok = game_overlay.forging_component_icon(c.actor)
            self.assertTrue((icons_dir / f'{tok}.png').is_file(), (c.actor, tok))

    def test_pouch_prereq_actors_g1_fix(self):
        bow_2 = forging.recipe_by_id('bow_2')
        slingshot_2 = forging.recipe_by_id('slingshot_2')
        self.assertEqual(bow_2.prereq_actor, 'Weapon_Range_Bow')
        self.assertEqual(slingshot_2.prereq_actor, 'Weapon_Range_SlingShot')
        self.assertEqual(progressive.pouch_name('Item_Range_Bow'), 'Weapon_Range_Bow')
        self.assertEqual(progressive.pouch_name('Item_Range_SlingShot'), 'Weapon_Range_SlingShot')

    def test_progressive_hierarchy_and_anti_downgrade_metadata(self):
        self.assertEqual(
            forging.higher_tier_actors(forging.recipe_by_id('bomb_bag_1')),
            ('Item_BombBag_Medium', 'Item_BombBag_Large'),
        )
        self.assertEqual(
            forging.higher_tier_actors(forging.recipe_by_id('bomb_bag_2')),
            ('Item_BombBag_Large',),
        )
        self.assertEqual(forging.higher_tier_actors(forging.recipe_by_id('bomb_bag_3')), ())
        self.assertEqual(
            forging.blocked_if_held_actors(forging.recipe_by_id('silver_scale')),
            ('Item_Scale_Silver', 'Item_Scale_Gold'),
        )
        self.assertEqual(
            forging.blocked_if_held_actors(forging.recipe_by_id('golden_scale')),
            ('Item_Scale_Gold',),
        )
        self.assertEqual(forging.blocked_if_held_actors(forging.recipe_by_id('hammer')), ())

    def test_wallet_tier_and_costs(self):
        self.assertEqual(forging.wallet_tier(0), 0)
        self.assertEqual(forging.wallet_tier(200), 0)
        self.assertEqual(forging.wallet_tier(201), 1)
        self.assertEqual(forging.wallet_tier(500), 1)
        self.assertEqual(forging.wallet_tier(501), 2)
        self.assertEqual(forging.wallet_tier(800), 2)

        gs = forging.recipe_by_id('golden_scale')
        self.assertEqual(forging.recipe_cost(gs, 'low'), 300)
        self.assertEqual(forging.recipe_cost(gs, 'normal'), 500)
        self.assertEqual(forging.recipe_cost(gs, 'high'), 800)
        self.assertEqual(forging.wallet_tier(forging.recipe_cost(gs, 'normal')), 1)
        self.assertEqual(forging.wallet_tier(forging.recipe_cost(gs, 'high')), 2)
        with self.assertRaises(ValueError):
            forging.recipe_cost(gs, 'invalid')

    def test_active_recipes_and_components_toggles(self):
        opts = rando_options.defaults()
        self.assertEqual(forging.active_recipes(opts), ())
        self.assertEqual(forging.active_components(opts), ())

        all_on = dict(opts, multi_piece_forging=True)
        self.assertEqual(len(forging.active_recipes(all_on)), 30)
        self.assertEqual(len(forging.active_components(all_on)), 84)

        scales_only = dict(
            opts,
            multi_piece_forging=True,
            forging_bag_upgrades=False,
            forging_scales=True,
            forging_core_items=False,
            forging_fairy_spells=False,
            forging_elemental_arrows=False,
        )
        self.assertEqual([r.id for r in forging.active_recipes(scales_only)], ['silver_scale', 'golden_scale'])
        self.assertEqual(len(forging.active_components(scales_only)), 6)

    def test_remake_world_actor_item_mapping(self):
        for comp in forging.COMPONENTS:
            self.assertEqual(item_actor(comp.name, 'KokiriForest'), comp.actor)
            self.assertEqual(actor_item(comp.actor, 'KokiriForest'), comp.name)
        self.assertEqual(item_actor('Bunny Hood', 'DeathMountainTrail'), 'Item_Mask_Bunny')
        self.assertEqual(actor_item('Item_Mask_Bunny', 'DeathMountainTrail'), 'Bunny Hood')

    def test_options_and_standalone_helpers(self):
        names = (
            'multi_piece_forging', 'forging_bag_upgrades', 'forging_scales',
            'forging_core_items', 'forging_fairy_spells', 'forging_elemental_arrows',
            'forging_membership_card', 'forging_cost_tier',
        )
        for name in names:
            opt = rando_options.BY_NAME[name]
            self.assertEqual(opt.tab, 'Forging')
            self.assertTrue(opt.help.strip(), name)
            self.assertIn(name, rando_options.REMAKE_ONLY)
            self.assertIn(name, rando_options.UNRECORDED)

        defaults = rando_options.defaults()
        self.assertFalse(rando_options.is_standalone_forging(defaults))
        standalone = rando_options.validate(
            dict(defaults, **rando_options.standalone_forging_overrides()),
            supported_only=True,
        )
        self.assertTrue(rando_options.is_standalone_forging(standalone))
        integrated = dict(defaults, multi_piece_forging=True, shuffle_chests=True)
        self.assertFalse(rando_options.is_standalone_forging(integrated))

    def test_archipelago_vendoring_and_specs(self):
        self.assertIn('catalog/forging.py', apworld_build.VENDORED)
        self.assertGreaterEqual(bridge.CATALOG_VERSION, 4)
        spec_names = {s['name'] for s in bridge.ap_option_specs()}
        for name in (
            'multi_piece_forging', 'forging_bag_upgrades', 'forging_scales',
            'forging_core_items', 'forging_fairy_spells', 'forging_elemental_arrows',
            'forging_membership_card', 'forging_cost_tier',
        ):
            self.assertIn(name, spec_names)

        # Verify vendored catalog/forging.py + all VENDORED modules import without zstd/evfl/ainb.
        names = [name[:-3].replace('/', '.') for name in apworld_build.VENDORED
                 if name.endswith('.py') and not name.endswith('__init__.py')]
        with tempfile.TemporaryDirectory() as folder:
            for name, source in apworld_build.vendored_files():
                destination = Path(folder) / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            script = '\n'.join([
                'import importlib, sys',
                'for blocked in ("zstandard", "evfl", "ainb"): sys.modules[blocked] = None',
                f'sys.path.insert(0, {folder!r})',
                f'for name in {names!r}: importlib.import_module("oot_rando." + name)',
            ])
            result = subprocess.run([sys.executable, '-I', '-c', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class ForgingNupActorTests(unittest.TestCase):
    def test_recipe_actors_exist_in_nup(self):
        from oot_rando.formats import byml_codec
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.soul_adapter import RSDB_FILES

        nup = Nup(NUP)
        try:
            dic, members = dictionaries(nup), effective_members(nup)
            actor_info = byml_codec.load(decompress(nup.read(members[RSDB_FILES['ActorInfo']]), dic))['root']
            pouch_info = byml_codec.load(decompress(nup.read(members[RSDB_FILES['PouchActorInfo']]), dic))['root']
        finally:
            nup.stream.close()

        actor_rows = {row['__RowId']: row for row in actor_info}
        pouch_ids = {row['__RowId'] for row in pouch_info}
        for r in forging.RECIPES:
            self.assertIn(r.output_actor, actor_rows, r.id)
            self.assertIn(r.output_actor, pouch_ids, r.id)
            if r.prereq_actor:
                self.assertIn(r.prereq_actor, pouch_ids, r.id)


if __name__ == '__main__':
    unittest.main()
