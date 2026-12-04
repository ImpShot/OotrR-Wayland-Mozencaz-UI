"""Verify Elemental Arrows are diverted to Key Items until the Fairy Bow is owned."""
import _src_path  # noqa: F401
import json
import os
import tempfile
import unittest
from pathlib import Path

from oot_rando.formats import byml_codec
from oot_rando.game.remake_world import PROGRESSIVE
from oot_rando.patching import bow_gated_arrows as bga
from oot_rando.patching import progressive
from oot_rando.patching.soul_adapter import MAX_ACTOR_NAME, RSDB_FILES, murmur3

NUP = os.environ.get('OOT_NUP')


class BowGatedArrowsUnitTests(unittest.TestCase):
    def test_held_actor_names_fit_limit(self):
        for elem in bga.ELEMENTS:
            actor = bga.HELD_ACTORS[elem]
            self.assertLessEqual(len(actor), MAX_ACTOR_NAME, actor)
            en = bga.held_arrow_texts(elem, 'USen')
            fr = bga.held_arrow_texts(elem, 'EUfr')
            self.assertIn('Fairy Bow', en['Caption'])
            self.assertIn('Arc', fr['Caption'])


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class BowGatedArrowsGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_progressive import FlowRun
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.qol_patches import ocarina_guide_on_get

        cls.FlowRun = FlowRun
        cls.nup = Nup(NUP)
        cls.d = dictionaries(cls.nup)
        cls.m = effective_members(cls.nup)
        cls.read = lambda self, p: (
            decompress(cls.nup.read(cls.m[p]), cls.d) if p.endswith('.zs') else cls.nup.read(cls.m[p])
        )
        cls.names = {
            row['__RowId']: row.get('ActorName', row['__RowId'])
            for row in byml_codec.load(cls.read(cls, RSDB_FILES['ActorInfo']))['root']
        }
        cls.bow_tokens = [progressive.token_actor('Bow', n) for n in (1, 2, 3)]
        guide = ocarina_guide_on_get(cls.read(cls, progressive.ACTION_GUIDE_FLOW))[0]
        guide, _ = progressive.add_converter(guide, cls.bow_tokens)
        cls.guide, cls.report = bga.add_bow_gate(guide)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def _new_game(self):
        return self.FlowRun(self.guide, self.names)

    def _run_item_get_hooks(self, game):
        # Simulates the start of ActionGuide / ActionGuideForShop: RandoProgressive then RandoBowGate
        game.run(progressive.CONVERTER_ENTRY)
        game.run(bga.GATE_ENTRY)

    def test_arrow_before_bow_is_diverted_then_restored_on_bow_pickup(self):
        game = self._new_game()

        # 1. Pick up Fire Arrows & Ice Arrows WITHOUT owning Fairy Bow
        game.add('Item_Arrow_Fire')
        self._run_item_get_hooks(game)
        self.assertEqual(game.pouch['Weapon_Range_Bow'], 0)
        self.assertEqual(game.pouch['Item_Arrow_Fire'], 0)
        self.assertEqual(game.pouch['Item_Held_Fire'], 1)
        self.assertTrue(game.flags.get('IsGet.Item_Arrow_Fire'))
        self.assertTrue(game.flags.get('RandoHeldArrow.Fire'))

        game.add('Item_Arrow_Ice')
        self._run_item_get_hooks(game)
        self.assertEqual(game.pouch['Weapon_Range_Bow'], 0)
        self.assertEqual(game.pouch['Item_Arrow_Ice'], 0)
        self.assertEqual(game.pouch['Item_Held_Ice'], 1)
        self.assertTrue(game.flags.get('RandoHeldArrow.Ice'))

        # Re-running RandoBowGate while still bowless is a clean no-op
        self._run_item_get_hooks(game)
        self.assertEqual(game.pouch['Item_Arrow_Fire'], 0)
        self.assertEqual(game.pouch['Item_Held_Fire'], 1)

        # 2. Now pick up Progressive Bow #1 -> converts to Weapon_Range_Bow AND unlocks both arrows in the same pass!
        game.add('Item_Prog_Bow_1')
        self._run_item_get_hooks(game)
        self.assertEqual(game.pouch['Weapon_Range_Bow'], 1)
        self.assertEqual(game.pouch['Item_Arrow_Fire'], 1)
        self.assertEqual(game.pouch['Item_Arrow_Ice'], 1)
        self.assertEqual(game.pouch['Item_Held_Fire'], 0)
        self.assertEqual(game.pouch['Item_Held_Ice'], 0)
        self.assertFalse(game.flags.get('RandoHeldArrow.Fire'))
        self.assertFalse(game.flags.get('RandoHeldArrow.Ice'))

        # 3. Picking up Light Arrows AFTER already owning Bow leaves Light Arrows natively in the Pouch
        game.add('Item_Arrow_Light')
        self._run_item_get_hooks(game)
        self.assertEqual(game.pouch['Item_Arrow_Light'], 1)
        self.assertEqual(game.pouch['Item_Held_Light'], 0)
        self.assertFalse(game.flags.get('RandoHeldArrow.Light'))

    def test_main_update_bow_gate_watchers_are_acyclic_across_all_states(self):
        import ainb

        raw_mu = self.read(bga.MAIN_UPDATE)
        patched_mu = bga.patch_main_update_bow_gate(
            progressive.patch_main_update(raw_mu, self.bow_tokens)
        )
        nodes = ainb.AINB.from_binary(patched_mu).as_dict()['Nodes']
        bg_group = nodes[nodes[0]['Plugs']['Child'][-1]['Node Index']]
        self.assertEqual(len(bg_group['Plugs']['Child']), 6)

        def eval_watcher(start_idx: int, flags: dict[str, bool]) -> str:
            cur = nodes[start_idx]
            for _ in range(16):
                if cur['Node Type'] == 'Element_BoolSelector':
                    qnode = nodes[cur['Queries'][0]]
                    fname = qnode['Parameters']['Inputs']['String'][0]['Default Value']
                    val = bool(flags.get(fname, False))
                    branch = 0 if val else 1
                    cur = nodes[cur['Plugs']['Child'][branch]['Node Index']]
                else:
                    return cur['Name']
            raise AssertionError('Watcher did not terminate')

        divert_fire_idx = bg_group['Plugs']['Child'][0]['Node Index']
        restore_fire_idx = bg_group['Plugs']['Child'][1]['Node Index']

        for got_arrow in (False, True):
            for held_flag in (False, True):
                for got_bow in (False, True):
                    state = {
                        'IsGet.Item_Arrow_Fire': got_arrow,
                        'RandoHeldArrow.Fire': held_flag,
                        'IsGet.Weapon_Range_Bow': got_bow,
                    }
                    div_act = eval_watcher(divert_fire_idx, state)
                    res_act = eval_watcher(restore_fire_idx, state)
                    want_div = got_arrow and (not held_flag) and (not got_bow)
                    want_res = held_flag and got_bow
                    self.assertEqual(
                        div_act == 'SeqOneShotRequestEvent',
                        want_div,
                        f'Divert mismatch for {state}',
                    )
                    self.assertEqual(
                        res_act == 'SeqOneShotRequestEvent',
                        want_res,
                        f'Restore mismatch for {state}',
                    )
                    self.assertFalse(want_div and want_res)

    def test_held_arrow_packs_and_full_seed_generation(self):
        from oot_rando.logic import rando_options
        from oot_rando.randomizer import randomizer_core

        messages = ['Mals/USen.Product.110.sarc.zs', 'Mals/EUfr.Product.110.sarc.zs']
        mod, new = bga.build_held_arrow_files(self.read, messages)
        for elem in bga.ELEMENTS:
            actor = bga.HELD_ACTORS[elem]
            self.assertIn(f'Pack/Actor/{actor}.pack.zs', new)
        pouch_rows = {
            r['__RowId']: r
            for r in byml_codec.load(mod[RSDB_FILES['PouchActorInfo']])['root']
        }
        for elem in bga.ELEMENTS:
            row = pouch_rows[bga.HELD_ACTORS[elem]]
            self.assertEqual(row['PouchCategory'], 'KeyItem')
            self.assertEqual(row['PouchTabCategory'], 'KeyItem')
            self.assertNotIn('WeaponType', row)

        gd_root = byml_codec.load(mod['GameData/GameDataList.Product.110.byml.zs'])['root']['Data']
        gd_bools = {
            int(e['Hash'])
            for e in gd_root['Bool']
            if e.get('SaveFileIndex') == 0
        }
        gd_ints = {
            int(e['Hash'])
            for e in gd_root['Int']
            if e.get('SaveFileIndex') == 0
        }
        for elem in bga.ELEMENTS:
            self.assertIn(murmur3(bga.HELD_FLAGS[elem]), gd_bools)
            self.assertIn(murmur3(f"PouchData.{bga.HELD_ACTORS[elem]}.StockNum"), gd_ints)

        # End-to-end minimal full seed generation & independent verify() check
        from oot_rando.randomizer.verify import verify

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'seed_out'
            settings = randomizer_core.Settings(
                seed='BOWGATE1',
                randomize_chests=False,
                open_forest=True,
                categories=dict.fromkeys(randomizer_core.CATEGORIES, False),
                full={
                    'open_kakariko': 'open',
                    'open_door_of_time': True,
                    'start_inventory_from_pool': {'Fire Arrows': 1},
                },
            )
            manifest = randomizer_core.generate(NUP, out, settings)
            self.assertTrue((out / 'romfs' / 'Pack' / 'Actor' / 'Item_Held_Fire.pack.zs').is_file())
            self.assertTrue((out / 'romfs' / 'Event' / 'EventFlow' / 'ActionGuide.bfevfl.zs').is_file())
            self.assertTrue((out / 'romfs' / 'Sequence' / 'MainUpdate.module.ainb').is_file())
            self.assertIn('bow_gated_arrows', manifest['skips'])
            tracking = json.loads((out / 'tracking.json').read_text(encoding='utf-8'))
            fa_hashes = {
                int(row['hash'])
                for row in tracking['inventory']
                if row['item'] == 'Fire Arrows'
            }
            self.assertIn(murmur3('IsGet.Item_Arrow_Fire'), fa_hashes)
            self.assertIn(murmur3('RandoHeldArrow.Fire'), fa_hashes)
            self.assertEqual(manifest['patch_revision'], randomizer_core.PATCH_REVISION)
            vreport = verify(NUP, out)
            self.assertTrue(vreport['beatable'])


if __name__ == '__main__':
    unittest.main()
