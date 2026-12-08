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
        # Lens of Truth ActorInfo.ActorName ('Armor_GlassTruth'), built-in Enemy Souls, and dynamic shop actors
        # must dispatch to DisplayGetByActorName
        shop_chart = parse_flow(extra_raw[item_toasts.DM_SY_SHOP_GET_FLOW]).flowchart
        shop_eps = {e.name: e for e in shop_chart.entry_points}
        shop_reached = reachable(shop_eps['ShopGet_Common'].main_event.v)
        dispatched = {
            ev.data.params.data.get('Value')
            for ev in shop_reached
            if getattr(ev.data, 'params', None) is not None and ev.data.params.data.get('GameDataName') == 'Shop_SelectItemName'
        }
        for actor in (
            'Armor_GlassTruth',
            'Obj_Rupee_Purple',
            'Obj_ArrowBundle_Medium',
            'Item_Soul_Stalfos',
            'Item_Soul_Tailpasaran',
            'Item_Soul_Tektite',
            'Item_AP_123456789abc',
        ):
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
                self.assertEqual(rep['suppressed_first_pickups'], len(item_toasts.FIRST_PICKUP_SUPPRESSED_FLAGS))
                self.assertTrue(rep['big_chest_event_setting'])

    def test_first_pickup_heart_magic_suppression_minor_actors_and_save_migration(self):
        from test_save_patch import progress
        from oot_rando.formats import byml_codec
        from oot_rando.game.tracking_metadata import GAMEDATA
        from oot_rando.patching import game_defaults, repeatable_adapter
        from oot_rando.patching.soul_adapter import murmur3
        from oot_rando.randomizer import save_patch

        self.assertEqual(
            repeatable_adapter.MINOR_ACTORS,
            frozenset(('Obj_Heart', 'Obj_MagicJar_Small', 'Obj_MagicJar_Large')),
        )
        self.assertTrue(repeatable_adapter.is_minor_reward('Obj_MagicJar_Large'))
        self.assertEqual(
            repeatable_adapter.pickup_pouch_settings('Obj_MagicJar_Large'),
            {'PlayGetEventManyTimes': False, 'IsAutoSaveAfterPlayGet': True},
        )

        gd_raw = self.raw(GAMEDATA)
        patched_gd = item_toasts.apply_first_pickup_suppression(gd_raw)
        self.assertEqual(
            game_defaults.read_defaults(patched_gd, item_toasts.FIRST_PICKUP_SUPPRESSED_FLAGS),
            item_toasts.FIRST_PICKUP_SUPPRESSED_FLAGS,
        )

        # Big chest EventSetting switches Dm_SY_Treasurebox away from AllHideEvent
        ev_raw = self.raw(qol_patches.EVENT_SETTINGS)
        patched_ev = item_toasts.patch_big_chest_event_setting(ev_raw)
        ev_rows = {r['__RowId']: r for r in byml_codec.load(patched_ev)['root']}
        self.assertEqual(
            ev_rows[item_toasts.BIG_CHEST_EVENT_ROW_ID]['EventSettingComponentList'],
            item_toasts.BIG_CHEST_EVENT_COMPONENT_LIST,
        )

        # Save migration upgrades existing saves for toast-enabled seeds while leaving toast-disabled seeds untouched
        marker = 'RandoSeed.' + ('d' * 64)
        save_bytes = progress({
            marker: 1,
            'HavePlayedGetEvent.Obj_Heart': 0,
            'HavePlayedGetEvent.Obj_MagicJar_Small': 0,
            'HavePlayedGetEvent.Obj_MagicJar_Large': 0,
            'HavePlayedGetEvent.Shop_Heart_Bundle': 0,
        })
        mf_on = {
            'seed_id': 'd' * 64,
            'app_version': '0.8.8-beta.1-tier4',
            'saves_from': '0.8.8-beta.1-tier4',
            'skips': {'item_toasts': {'mals': []}},
        }
        vals_on = save_patch.migration_values(mf_on)
        _, changes_on, _ = save_patch.plan_patch(save_bytes, vals_on, [marker])
        self.assertEqual(
            sorted(name for name, _, _ in changes_on),
            sorted(item_toasts.FIRST_PICKUP_SUPPRESSED_FLAGS),
        )
        mf_off = {'seed_id': 'd' * 64, 'app_version': '0.8.8-beta.1-tier4', 'skips': {}}
        self.assertEqual(save_patch.migration_values(mf_off), {})

    def test_bow_gated_arrow_captions_and_bowless_smithy_forging(self):
        from oot_rando.catalog import forging
        from oot_rando.formats import msbt
        from oot_rando.formats.inspect_resources import sarc
        from oot_rando.patching import forging_adapter

        messages = ['Mals/USen.Product.110.sarc.zs', 'Mals/EUfr.Product.110.sarc.zs']
        mod, _ = bow_gated_arrows.build_held_arrow_files(self.raw, messages)
        usen_pouch = msbt.read_messages(dict(sarc(mod['Mals/USen.Product.110.sarc.zs']))['ActorMsg/PouchContent.msbt'])
        eufr_pouch = msbt.read_messages(dict(sarc(mod['Mals/EUfr.Product.110.sarc.zs']))['ActorMsg/PouchContent.msbt'])
        for elem in bow_gated_arrows.ELEMENTS:
            actor = bow_gated_arrows.ARROW_ACTORS[elem]
            self.assertIn(b'Fairy Bow', usen_pouch[f'{actor}_GetCaption'])
            self.assertIn(b'acquired', usen_pouch[f'{actor}_GetMessage'].lower())
            self.assertIn("Arc des Fées".encode('utf-8'), eufr_pouch[f'{actor}_GetCaption'])

        # Smithy MSBT + EventFlow allow forging Elemental Arrows before Fairy Bow and run RandoBowGate
        med_entries_en = forging_adapter.smithy_msbt_entries(
            'Npc_Goron_Medigoron_Adult', 'medigoron', forging.RECIPES, language='USen',
        )
        big_entries_en = forging_adapter.smithy_msbt_entries(
            'Npc_Goron_Biggoron_Adult', 'biggoron', forging.RECIPES, language='USen',
        )
        self.assertIn('Fairy Bow', med_entries_en['RandoForge_DoneNoBow_fire_arrows'])
        self.assertIn('Fairy Bow', big_entries_en['RandoForge_DoneNoBow_ice_arrows'])
        self.assertIn('Fairy Bow', big_entries_en['RandoForge_DoneNoBow_light_arrows'])

        med_patched = forging_adapter.patch_smithy_flow(
            'Npc_Goron_Medigoron_Adult',
            self.raw('Event/EventFlow/Npc_Goron_Medigoron_Adult.bfevfl.zs'),
            forging.RECIPES,
        )
        med_chart = parse_flow(med_patched).flowchart
        med_names = [ev.name for ev in med_chart.events]
        # No prereq block on fire_arrows, and RF_BowGate_fire_arrows + RF_DoneNoBowMsg_fire_arrows exist!
        self.assertFalse(any(n.startswith('RF_Prereq_fire_arrows_') for n in med_names))
        self.assertTrue(any(n.startswith('RF_BowGate_fire_arrows_') for n in med_names))
        self.assertTrue(any(n.startswith('RF_DoneNoBowMsg_fire_arrows_') for n in med_names))

    def test_in_game_toasts_toggle_reconcile_ap_mailbox_and_midna_overlay(self):
        from test_ap_mailbox import MailboxSimulator
        from oot_rando.formats import byml_codec, msbt
        from oot_rando.formats.inspect_resources import sarc
        from oot_rando.midnas_devotion.core import config as midna_config, formats as midna_formats
        from oot_rando.patching import ap_mailbox
        from oot_rando.patching.soul_adapter import RSDB_FILES
        from oot_rando.randomizer import qol_install
        from oot_rando.randomizer.artifact import read_artifact
        from oot_rando.randomizer.randomizer_core import CATEGORIES, Settings, generate, settings_identity
        from oot_rando.randomizer.verify import verify

        # 1. Settings identity stays identical between in_game_toasts=True and False while round-tripping cleanly
        s_on = Settings('toggle-id', randomize_chests=False, open_forest=True, in_game_toasts=True)
        s_off = Settings('toggle-id', randomize_chests=False, open_forest=True, in_game_toasts=False)
        self.assertNotIn('in_game_toasts', s_on.to_dict())
        self.assertIs(s_off.to_dict()['in_game_toasts'], False)
        self.assertEqual(settings_identity(s_on), settings_identity(s_off))
        self.assertIs(Settings.from_dict(s_on.to_dict()).in_game_toasts, True)
        self.assertIs(Settings.from_dict(s_off.to_dict()).in_game_toasts, False)

        # 2. ap_mailbox with toasts=False grants items & sets Got=True without opening UI toast actions
        pouch_names = {
            row['__RowId']: row.get('ActorName', row['__RowId'])
            for row in byml_codec.load(self.raw(RSDB_FILES['ActorInfo']))['root']
        }
        ap_items = ap_mailbox.records([
            {'item': 'Rupees (20)', 'location': 'L1', 'player': 'Ami'},
            {'item': 'Kokiri Sword', 'location': 'L2', 'player': 'Ami'},
            {'item': 'Progressive Hookshot', 'location': 'L3', 'player': 'Ami'},
        ])
        ap_flow_off = ap_mailbox.add_entries(self.raw(ap_mailbox.FLOW_PATH), ap_items, toasts=False)
        sim = MailboxSimulator(ap_flow_off, pouch_names)
        sim.flags[ap_mailbox.SIGNAL] = True
        for rec in ap_items:
            sim.flags[rec['recv']] = True
        sim.run(ap_mailbox.DISPATCH)
        self.assertEqual(sim.toasts, [])
        for rec in ap_items:
            self.assertTrue(sim.flags[rec['got']])
            self.assertFalse(sim.flags[rec['recv']])

        # 3. Full seed generation with in_game_toasts=False + reconcile_seed_toasts(Off -> On -> Off)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            seed_dir = tmp_path / 'ImpShot_Seed'
            full_opts = {
                'fast_chests': True,
                'shuffle_pots': 'all',
                'shopsanity': '2',
                'open_kakariko': 'open',
                'open_door_of_time': True,
                'gerudo_fortress': 'fast',
            }
            mf_off = generate(
                NUP,
                seed_dir,
                Settings(
                    seed='reconcile-seed',
                    randomize_chests=False,
                    open_forest=True,
                    skip_chest_cutscenes=True,
                    in_game_toasts=False,
                    categories=dict.fromkeys(CATEGORIES, False),
                    full=full_opts,
                ),
            )
            self.assertNotIn('item_toasts', mf_off['skips'])
            self.assertIn('quick_chest', mf_off['skips'])
            self.assertIn('quick_small_chest', mf_off['skips'])
            read_artifact(seed_dir)
            rep_off = verify(NUP, seed_dir)
            self.assertTrue(rep_off['beatable'])
            self.assertNotIn('toast_flows', rep_off)

            sig_off = midna_config.AppConfig.compute_merge_signature(rando_path=str(seed_dir), thin_overlay=True)

            # No-op when already False
            noop_off = item_toasts.reconcile_seed_toasts(seed_dir, NUP, enabled=False)
            self.assertFalse(noop_off['changed'])

            # Toggle False -> True in-place (preserving seed_id and custom marker file)
            (seed_dir / '.impshot_marker').write_text('keep', encoding='utf-8')
            rec_on = item_toasts.reconcile_seed_toasts(seed_dir, NUP, enabled=True)
            self.assertTrue(rec_on['changed'])
            self.assertEqual(rec_on['seed_id'], mf_off['seed_id'])
            self.assertEqual((seed_dir / '.impshot_marker').read_text(encoding='utf-8'), 'keep')
            mf_on, _ = read_artifact(seed_dir)
            self.assertIn('item_toasts', mf_on['skips'])
            # Stale patch_revision must NOT force a silent seed regenerate on Play when toast flows already match
            stale_rev_mf = dict(mf_on, patch_revision=1)
            self.assertTrue(item_toasts.seed_toasts_reconciled(stale_rev_mf, enabled=True))
            self.assertFalse(item_toasts.seed_toasts_reconciled(stale_rev_mf, enabled=False))
            rep_on = verify(NUP, seed_dir)
            self.assertEqual(rep_on['toast_flows'], 8)
            self.assertEqual(rep_on['toast_mals'], 16)

            sig_on = midna_config.AppConfig.compute_merge_signature(rando_path=str(seed_dir), thin_overlay=True)
            self.assertNotEqual(sig_off, sig_on)

            # Verify Midna 3-way Mals merge preserves SimpleInfo_00.msbt, derived <actor>_Name, and Arrow captions
            zsdic_dir = tmp_path / 'romfs_base' / 'Pack'
            zsdic_dir.mkdir(parents=True)
            (zsdic_dir / 'ZsDic.pack.zs').write_bytes(self.nup.read(self.members['Pack/ZsDic.pack.zs']))
            base_mal = tmp_path / 'romfs_base' / 'Mals' / 'USen.Product.110.sarc.zs'
            base_mal.parent.mkdir(parents=True)
            base_mal.write_bytes(self.nup.read(self.members['Mals/USen.Product.110.sarc.zs']))
            codecs = midna_formats.CodecBundle(str(tmp_path / 'romfs_base'))
            merged_mal = tmp_path / 'merged_USen.Product.110.sarc.zs'
            actor_aliases = item_toasts.actor_aliases_from_actor_info(
                self.decompress((seed_dir / 'romfs' / RSDB_FILES['ActorInfo']).read_bytes(), self.d)
            )
            midna_formats.merge_mals_layers(
                str(base_mal),
                [(str(seed_dir / 'romfs' / 'Mals' / 'USen.Product.110.sarc.zs'), str(base_mal))],
                str(merged_mal),
                codecs,
                synthesize_shop_captions=True,
                actor_aliases=actor_aliases,
            )
            merged_raw, _ = midna_formats.read_maybe_zstd(str(merged_mal), codecs)
            merged_files = dict(sarc(merged_raw))
            merged_si = msbt.read_messages(merged_files[item_toasts.SIMPLE_INFO_MSBT])
            for lbl in item_toasts.SIMPLE_INFO_TOAST_LABELS:
                self.assertEqual(merged_si[lbl], item_toasts.toast_message_bytes('USen'))
            merged_pouch = msbt.read_messages(merged_files[item_toasts.POUCH_CONTENT_MSBT])
            self.assertIn(b'Fairy Bow', merged_pouch['Item_Arrow_Fire_GetCaption'])
            sample_once = next(k for k in actor_aliases if k.startswith('Obj_RandoOnce_'))
            self.assertIsNotNone(merged_pouch.get(f'{sample_once}_Name'))

            # QoL install & reconciliation with explicit in_game_toasts
            mods_dir = tmp_path / '0400486024DEC000'
            mods_dir.mkdir()
            qol_res = qol_install.install_qol(NUP, mods_dir, intro_skip=False, fast_chests=False, in_game_toasts=True)
            self.assertTrue((qol_res.folder / 'romfs' / item_toasts.DM_SY_GET_FLOW).is_file())
            qol_noop = qol_install.reconcile_seed_toasts(qol_res.folder, NUP, enabled=True)
            self.assertFalse(qol_noop['changed'])
            qol_off = qol_install.reconcile_seed_toasts(qol_res.folder, NUP, enabled=False)
            self.assertTrue(qol_off['changed'])
            self.assertFalse((qol_res.folder / 'romfs' / item_toasts.DM_SY_GET_FLOW).is_file())

    def test_seed_loadout_and_placement_normalization(self):
        from oot_rando.logic import rando_options
        from oot_rando.seed_loadouts import SeedLoadoutStore

        for raw_val, expected in (
            ('top_right', 'top_right'),
            ('Top Center', 'top_center'),
            ('bottom-left', 'bottom_left'),
            ('invalid_spot', 'top_right'),
            (None, 'top_right'),
        ):
            self.assertEqual(item_toasts.normalize_toast_placement(raw_val), expected)

        with tempfile.TemporaryDirectory() as td:
            store = SeedLoadoutStore(td)
            store.save_loadout(
                'No Toasts Run',
                open_forest=True,
                skulltulas_always_present=False,
                skip_locked_cutscenes=True,
                skip_auto_dialogues=True,
                skip_chest_cutscenes=True,
                auto_skip_cutscenes=False,
                in_game_toasts=False,
                full_values=rando_options.defaults(),
            )
            resolved = store.resolve_loadout_payload('No Toasts Run')
            self.assertIsNotNone(resolved)
            payload, _ = resolved
            self.assertIs(payload['in_game_toasts'], False)

    def test_qt_ui_toast_toggle_and_placement_controls(self):
        from unittest import mock
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from oot_rando.gui_qt import state as qt_state
        from oot_rando.gui_qt.new_seed_page_qt import NewSeedPageQt
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.setup_page import SetupPage

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            with mock.patch.object(qt_state, 'STATE', td_path):
                st = qt_state.QtAppState()
                self.assertIs(st.in_game_toasts, True)
                self.assertEqual(st.toast_placement, 'top_right')

                page = NewSeedPageQt(st)
                self.assertIn('in_game_toasts', page._skip_cbs)
                self.assertTrue(page._skip_cbs['in_game_toasts'].isChecked())
                page._skip_cbs['in_game_toasts'].setChecked(False)
                self.assertIs(st.in_game_toasts, False)
                self.assertFalse(page.toast_placement_combo.isEnabled())
                built = page.build_settings()
                self.assertIs(built.in_game_toasts, False)

                dlg = OverlayOptionsDialog(st)
                self.assertFalse(dlg.in_game_toasts_cb.isChecked())
                dlg.in_game_toasts_cb.setChecked(True)
                idx = dlg.toast_placement_combo.findData('bottom_center')
                dlg.toast_placement_combo.setCurrentIndex(idx)
                self.assertIs(st.in_game_toasts, True)
                self.assertEqual(st.toast_placement, 'bottom_center')
                dlg.reject()
                self.assertIs(st.in_game_toasts, False)
                self.assertEqual(st.toast_placement, 'top_right')

                captured_qol = []
                setup = SetupPage(st, on_install_qol=lambda *args: captured_qol.append(args))
                setup.qol_intro_cb.setChecked(False)
                setup.qol_chests_cb.setChecked(False)
                setup.qol_toasts_cb.setChecked(True)
                setup._handle_qol_click()
                self.assertEqual(captured_qol, [(False, False, True)])


if __name__ == '__main__':
    unittest.main()
