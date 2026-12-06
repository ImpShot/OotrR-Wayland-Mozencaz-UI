"""End-to-end integration tests for unified non-blocking HUD item toasts."""
import _src_path  # noqa: F401
import os
import tempfile
import unittest
from pathlib import Path

from oot_rando.catalog.traps import ALL_TRAPPED, trap_item
from oot_rando.formats.evfl_tools import parse_flow
from oot_rando.patching import (
    bow_gated_arrows,
    fake_traps,
    item_toasts,
    key_adapter,
    progressive,
    qol_patches,
    shop_bottles,
    story_fixes,
)
from oot_rando.patching.event_info import reachable

NUP = os.environ.get('OOT_NUP')


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class ItemToastsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members

        cls.nup = Nup(NUP)
        cls.d = dictionaries(cls.nup)
        cls.members = effective_members(cls.nup)
        cls.decompress = staticmethod(decompress)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def raw(self, path: str) -> bytes:
        return self.decompress(self.nup.read(self.members[path]), self.d)

    def test_apply_item_toasts_patches_all_eight_flows_cleanly(self):
        extra_raw = {}
        guide = self.raw(item_toasts.ACTION_GUIDE_FLOW)
        guide, _ = qol_patches.ocarina_guide_on_get(guide)
        guide, _ = key_adapter.add_key_hook(guide, key_adapter.key_records(['Small Key Ring (Forest Temple)']))
        guide, _ = fake_traps.add_trap_hook(guide, fake_traps.trap_records([trap_item(next(iter(ALL_TRAPPED)))]))
        guide, _ = progressive.add_converter(guide, ['Item_Prog_Bow_1'])
        guide, _ = bow_gated_arrows.add_bow_gate(guide)
        guide, _ = story_fixes.zelda_escape_on_item_get(guide, story_fixes.escape_stones({}))
        extra_raw[item_toasts.ACTION_GUIDE_FLOW] = guide

        report = item_toasts.apply_item_toasts(
            extra_raw,
            lambda p: extra_raw[p] if p in extra_raw else self.raw(p),
            extra_shop_actors=['Item_Soul_Stalfos', 'Item_AP_123456789abc', 'Item_Prog_Bow_1'],
        )
        self.assertEqual(set(extra_raw), set(item_toasts.TOAST_FLOWS))
        self.assertEqual(
            report['dm_sy_shop_get']['extra_actors'],
            ['Item_AP_123456789abc', 'Item_Soul_Stalfos'],
        )
        # Lens of Truth ActorInfo.ActorName ('Armor_GlassTruth') and dynamic shop actors must dispatch to DisplayGetByActorName
        shop_chart = parse_flow(extra_raw[item_toasts.DM_SY_SHOP_GET_FLOW]).flowchart
        shop_eps = {e.name: e for e in shop_chart.entry_points}
        shop_reached = reachable(shop_eps['ShopGet_Common'].main_event.v)
        dispatched = {
            ev.data.params.data.get('Value')
            for ev in shop_reached
            if getattr(ev.data, 'params', None) is not None and ev.data.params.data.get('GameDataName') == 'Shop_SelectItemName'
        }
        for actor in ('Armor_GlassTruth', 'Obj_Rupee_Purple', 'Obj_ArrowBundle_Medium', 'Item_Soul_Stalfos', 'Item_AP_123456789abc'):
            self.assertIn(actor, dispatched)
        self.assertNotIn('Item_Prog_Bow_1', dispatched)

        # Shop bottles compose cleanly with DisplayShop
        patched_display_shop, _ = shop_bottles.patch_display_shop(self.raw(shop_bottles.DISPLAY_SHOP_FLOW))
        self.assertIsNotNone(parse_flow(patched_display_shop))

        # SimpleInfo_00.msbt patches cleanly across all 16 Mals archives and tokenizes as valid MSBT
        from oot_rando.formats import msbt
        from oot_rando.formats.inspect_resources import sarc
        mals_paths = item_toasts.apply_toast_mals(
            extra_raw,
            self.members,
            lambda p: extra_raw[p] if p in extra_raw else self.raw(p),
        )
        self.assertEqual(len(mals_paths), 16)
        usen_files = dict(sarc(extra_raw['Mals/USen.Product.110.sarc.zs']))
        usen_msgs = msbt.read_messages(usen_files[item_toasts.SIMPLE_INFO_MSBT])
        for lbl in item_toasts.SIMPLE_INFO_TOAST_LABELS:
            raw_msg = usen_msgs[lbl]
            self.assertEqual(raw_msg, item_toasts.toast_message_bytes('USen'))
            self.assertIsNotNone(msbt.tokenize_msbt_message(raw_msg))

    def test_seed_generation_and_verify_with_fast_chests_on_and_off(self):
        from oot_rando.randomizer.randomizer_core import CATEGORIES, PATCH_REVISION, Settings, generate
        from oot_rando.randomizer.verify import verify

        for fast_flag in (False, True):
            with self.subTest(fast_chests=fast_flag), tempfile.TemporaryDirectory() as tmp:
                seed_dir = Path(tmp) / f'seed_{int(fast_flag)}'
                settings = Settings(
                    seed=f'toast-verify-{int(fast_flag)}',
                    randomize_chests=False,
                    open_forest=True,
                    skip_chest_cutscenes=fast_flag,
                    categories=dict.fromkeys(CATEGORIES, False),
                    full={
                        'fast_chests': fast_flag,
                        'shopsanity': 'all',
                        'tokensanity': 'all',
                        'shuffle_enemy_spawns': 'bosses',
                        'multi_piece_forging': True,
                        'open_kakariko': 'open',
                        'open_door_of_time': True,
                        'gerudo_fortress': 'fast',
                    },
                )
                manifest = generate(NUP, seed_dir, settings)
                self.assertEqual(manifest['patch_revision'], PATCH_REVISION)
                self.assertIn('item_toasts', manifest['skips'])
                self.assertEqual(len(manifest['skips']['item_toasts']['mals']), 16)
                self.assertNotIn('quick_chest', manifest['skips'])
                self.assertNotIn('quick_small_chest', manifest['skips'])
                rep = verify(NUP, seed_dir)
                self.assertTrue(rep['beatable'])
                self.assertEqual(rep['toast_flows'], 8)
                self.assertEqual(rep['toast_mals'], 16)


if __name__ == '__main__':
    unittest.main()
