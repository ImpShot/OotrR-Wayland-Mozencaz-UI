"""Tests for multi-piece smithy forging romfs patching, item packs, metadata, and verification."""
import _src_path  # noqa: F401
import json
import os
import tempfile
import unittest
from pathlib import Path

from oot_rando.catalog import forging
from oot_rando.formats import byml_codec, msbt
from oot_rando.formats.evfl_tools import case_target, parse_flow
from oot_rando.formats.inspect_resources import Byml
from oot_rando.game import item_forms, tracking_metadata
from oot_rando.logic import rando_options
from oot_rando.patching import ap_mailbox, forging_adapter, npc_soul_adapter, progressive
from oot_rando.patching.qol_patches import EVENT_SETTINGS
from oot_rando.patching.soul_adapter import GAMEDATA, MESSAGE_FILE, RSDB_FILES, murmur3

NUP = os.environ.get('OOT_NUP')


class ForgingPatchingUnitTests(unittest.TestCase):
    def test_all_84_components_map_via_remote_actor_and_item_forms(self):
        self.assertEqual(len(forging.COMPONENTS), 84)
        specs = forging_adapter.part_specs(forging.RECIPES)
        self.assertEqual(len(specs), 84)

        seen_actors = set()
        for part in forging.COMPONENTS:
            self.assertLessEqual(len(part.actor), 31, part.actor)
            self.assertTrue(part.actor.startswith('Item_Part_'))
            self.assertNotIn(part.actor, seen_actors)
            seen_actors.add(part.actor)
            self.assertEqual(ap_mailbox.remote_actor(part.name), part.actor)
            self.assertEqual(item_forms.form_actor(part.actor, 'chest'), part.actor)
            for form, sk in (('world', False), ('world', True), ('shop', False)):
                derived = item_forms.form_actor(part.actor, form, skulltula_drop=sk)
                self.assertTrue(item_forms.is_derived(derived), (part.actor, form, sk, derived))
                self.assertEqual(item_forms.canonical_of(derived), part.actor)

    def test_tracking_metadata_records_parts_recipes_and_membership_alias(self):
        fake_gamedata = byml_codec.dump({
            'endian': '<',
            'version': 7,
            'root': {
                'Data': {
                    'Bool': [
                        {'Hash': byml_codec.U32(murmur3('IsGet.Item_ClaimCheck')), 'SaveFileIndex': 0},
                        *[{'Hash': byml_codec.U32(murmur3(f'IsGet.{c.actor}')), 'SaveFileIndex': 0} for c in forging.COMPONENTS],
                        *[{'Hash': byml_codec.U32(murmur3(f'RandoCraft.{r.id}')), 'SaveFileIndex': 0} for r in forging.RECIPES],
                    ],
                    'Int': [
                        {'Hash': byml_codec.U32(murmur3(f'PouchData.{c.actor}.StockNum')), 'SaveFileIndex': 0}
                        for c in forging.COMPONENTS
                    ],
                    'Bool64bitKey': [],
                }
            }
        })
        options_on = dict(rando_options.defaults(), multi_piece_forging=True, forging_membership_card=True)
        meta_on = tracking_metadata.build_tracking('TEST', [], {'options': options_on}, lambda _p: fake_gamedata)
        inv_on = {e['item']: e['hash'] for e in meta_on['inventory']}
        cnt_on = {e['item']: e['hash'] for e in meta_on['counters']}
        self.assertEqual(inv_on.get('Biggoron Membership Card'), str(murmur3('IsGet.Item_ClaimCheck')))
        for comp in forging.COMPONENTS:
            self.assertEqual(inv_on.get(comp.name), str(murmur3(f'IsGet.{comp.actor}')))
            self.assertEqual(cnt_on.get(comp.name), str(murmur3(f'PouchData.{comp.actor}.StockNum')))
        for recipe in forging.RECIPES:
            self.assertEqual(inv_on.get(f'RandoCraft.{recipe.id}'), str(murmur3(f'RandoCraft.{recipe.id}')))

        options_no_card = dict(rando_options.defaults(), multi_piece_forging=True, forging_membership_card=False)
        meta_no_card = tracking_metadata.build_tracking('TEST', [], {'options': options_no_card}, lambda _p: fake_gamedata)
        inv_no_card = {e['item']: e['hash'] for e in meta_no_card['inventory']}
        self.assertNotIn('Biggoron Membership Card', inv_no_card)


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class ForgingPatchingGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.game.world_maps import effective_members

        cls.nup = Nup(NUP)
        cls.d = dictionaries(cls.nup)
        cls.m = effective_members(cls.nup)
        cls.sarc = staticmethod(sarc)
        cls.read_raw = staticmethod(
            lambda p: decompress(cls.nup.read(cls.m[p]), cls.d) if p.endswith('.zs') else cls.nup.read(cls.m[p])
        )
        cls.mal_paths = sorted(m for m in cls.m if m.startswith('Mals/') and '.Product.110.' in m)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def test_build_part_files_packs_derived_rsdb_gamedata_and_msbt(self):
        modified, new = forging_adapter.build_part_files(
            self.read_raw,
            forging.RECIPES,
            self.mal_paths,
            membership_card=True,
            adult_bunny_hood=True,
        )

        # All 69 Item_Part_* packs + derived world/drop/shop packs work cleanly
        for part in forging.COMPONENTS:
            pack_path = f'Pack/Actor/{part.actor}.pack.zs'
            self.assertIn(pack_path, new)
        sample_actor = forging.COMPONENTS[0].actor
        sample_derived = sorted({
            item_forms.form_actor(sample_actor, 'world'),
            item_forms.form_actor(sample_actor, 'shop'),
        })
        packs_cache = {sample_actor: self.sarc(new[f'Pack/Actor/{sample_actor}.pack.zs'][0])}

        def _read_pack(actor_name):
            if actor_name not in packs_cache:
                packs_cache[actor_name] = self.sarc(self.read_raw(f'Pack/Actor/{actor_name}.pack.zs'))
            return packs_cache[actor_name]

        tables = {
            name: byml_codec.load(modified[path])['root']
            for name, path in RSDB_FILES.items()
        }
        for d_actor in sample_derived:
            d_pack, _ = item_forms.build_pack(d_actor, _read_pack, byml_codec)
            self.assertIn(f'Actor/{d_actor}.engine__actor__ActorParam.bgyml', self.sarc(d_pack))
        item_forms.add_rsdb_rows(tables, sample_derived)
        for tname, rows in tables.items():
            ids = {r['__RowId'] for r in rows if isinstance(r, dict) and '__RowId' in r}
            for d_actor in sample_derived:
                self.assertIn(d_actor, ids, (tname, d_actor))

        # GameData Bool (SaveFileIndex==0) + PouchData.*.StockNum Int (SaveFileIndex==0) + RandoCraft.*
        gd_data = byml_codec.load(modified[GAMEDATA])['root']['Data']
        bools = {int(e['Hash']) for e in gd_data['Bool'] if e.get('SaveFileIndex') == 0}
        ints = {int(e['Hash']) for e in gd_data['Int'] if e.get('SaveFileIndex') == 0}
        for part in forging.COMPONENTS:
            self.assertIn(murmur3(f'IsGet.{part.actor}'), bools, part.actor)
            self.assertIn(murmur3(f'PouchData.{part.actor}.StockNum'), ints, part.actor)
        for recipe in forging.RECIPES:
            self.assertIn(murmur3(f'RandoCraft.{recipe.id}'), bools, recipe.id)

        # Adult Bunny Hood AdultEquipment in PouchActorInfo
        pouch_rows = {
            r['__RowId']: r
            for r in byml_codec.load(modified[RSDB_FILES['PouchActorInfo']])['root']
            if isinstance(r, dict) and '__RowId' in r
        }
        for bunny_actor in forging_adapter.BUNNY_ACTORS:
            self.assertEqual(pouch_rows[bunny_actor].get('AdultEquipment'), forging_adapter.BUNNY_ADULT_EQUIP)

        # Biggoron Membership Card localized captions in EN and FR
        usen = dict(self.sarc(modified['Mals/USen.Product.110.sarc.zs']))
        self.assertEqual(
            msbt.read_messages(usen[MESSAGE_FILE])[f'{forging_adapter.CLAIM_CHECK_ACTOR}_Name'],
            b'Biggoron Membership Card\x00',
        )
        eufr = dict(self.sarc(modified['Mals/EUfr.Product.110.sarc.zs']))
        self.assertEqual(
            msbt.read_messages(eufr[MESSAGE_FILE])[f'{forging_adapter.CLAIM_CHECK_ACTOR}_Name'],
            b'Carte de Membre Biggoron\x00',
        )

    def test_smithy_eventflows_preserve_vanilla_gates_and_wrap_with_goron_language(self):
        extra = {}
        report = forging_adapter.patch_smithy_files(
            extra,
            self.m,
            self.read_raw,
            forging.RECIPES,
            cost_tier='normal',
            membership_card=True,
        )
        self.assertIn('Event/EventFlow/Npc_Goron_Medigoron_Child.bfevfl.zs', report['flows'])
        self.assertIn('Event/EventFlow/Npc_Goron_Medigoron_Adult.bfevfl.zs', report['flows'])
        self.assertIn('Event/EventFlow/Npc_Goron_Biggoron_Adult.bfevfl.zs', report['flows'])

        # Check Medigoron Adult preserves Shop_Sword_Giant (Event19) alongside Forge & Just Chat
        med_adult = parse_flow(extra['Event/EventFlow/Npc_Goron_Medigoron_Adult.bfevfl.zs']).flowchart
        med_eps = {ep.name: ep for ep in med_adult.entry_points}
        self.assertIn(forging_adapter.FORGE_ENTRY, med_eps)
        med_evs = {ev.name: ev for ev in med_adult.events}
        top_talk = med_evs['Event54'].data.nxt.v
        self.assertTrue(top_talk.name.startswith('RF_TopTalk_'))
        top_choice = top_talk.data.nxt.v
        self.assertTrue(top_choice.name.startswith('RF_TopChoice_'))
        self.assertTrue(top_choice.data.cases[0].v.name.startswith('RF_OpenForge_'))
        self.assertEqual(top_choice.data.cases[1].v.name, 'Event19')  # Giant's Knife vanilla 200r path
        self.assertTrue(top_choice.data.cases[2].v.name.startswith('RF_Bye_'))

        # Check Biggoron Adult preserves first-meeting/camera/trade gating & Claim Check persistence
        big_raw = extra['Event/EventFlow/Npc_Goron_Biggoron_Adult.bfevfl.zs']
        big = parse_flow(big_raw).flowchart
        big_evs = {ev.name: ev for ev in big.events}
        self.assertTrue(any(
            getattr(getattr(ev.data, 'actor_query', None), 'v', None)
            and ev.data.actor_query.v.v == 'EventQueryHaveTalked'
            for ev in big.events
        ))
        # First-meeting & camera events still come BEFORE RF_TopTalk
        self.assertTrue(big_evs['Event3'].data.nxt.v.name.startswith('RF_TopTalk_'))
        self.assertTrue(big_evs['Event239'].data.nxt.v.name.startswith('RF_TopTalk_'))
        # Trade claim Event123 still exists & Item_ClaimCheck is never removed
        self.assertIn('Event123', big_evs)
        for ev in big.events:
            pdata = dict(ev.data.params.data) if getattr(ev.data, 'params', None) else {}
            if pdata.get('Actor') == 'Item_ClaimCheck':
                self.assertGreaterEqual(int(pdata.get('Num', 0)), 0)
        # RandoForge_Entry enforces IsGet.Item_ClaimCheck when membership_card=True
        check_card = next(ev for name, ev in big_evs.items() if name.startswith('RF_CheckCard_'))
        self.assertEqual(check_card.data.params.data.get('GameDataName'), 'IsGet.Item_ClaimCheck')
        # Progressive prereq check uses pouch_name (e.g. bow_3 -> Item_Quiver_Medium, slingshot_2 -> Weapon_Range_SlingShot)
        prereq_bow3 = next(ev for name, ev in big_evs.items() if name.startswith('RF_Prereq_bow_3_'))
        self.assertEqual(
            prereq_bow3.data.params.data.get('GameDataName'),
            f'IsGet.{progressive.pouch_name(forging.recipe_by_id("bow_3").prereq_actor)}',
        )
        med_child = parse_flow(extra['Event/EventFlow/Npc_Goron_Medigoron_Child.bfevfl.zs']).flowchart
        med_child_evs = {ev.name: ev for ev in med_child.events}
        prereq_sling2 = next(ev for name, ev in med_child_evs.items() if name.startswith('RF_Prereq_slingshot_2_'))
        self.assertEqual(
            prereq_sling2.data.params.data.get('GameDataName'),
            f'IsGet.{progressive.pouch_name(forging.recipe_by_id("slingshot_2").prereq_actor)}',
        )
        # Adult Bunny Hood grants Item_Mask_Bunny when Armor_Child_Mask_Bunny isn't owned yet
        has_bunny = next(ev for name, ev in big_evs.items() if name.startswith('RF_HasBunny_'))
        give_bunny = next(ev for name, ev in big_evs.items() if name.startswith('RF_GiveBunny_'))
        self.assertEqual(has_bunny.data.params.data.get('GameDataName'), 'IsGet.Armor_Child_Mask_Bunny')
        self.assertEqual(give_bunny.data.params.data.get('ActorName'), 'Item_Mask_Bunny')
        # Anti-downgrade guard excludes superseded/completed options from TalkChoice
        excl_events = [
            dict(ev.data.params.data)
            for ev in big.events
            if getattr(ev.data, 'actor_action', None)
            and ev.data.actor_action.v.v == 'EventTriggerExcludeNextTalkChoice'
        ]
        self.assertTrue(any(
            d.get('ChoiceExcludeGameData1') == 'RandoCraft.golden_scale'
            for d in excl_events
        ))

        # Native EventSetting rows gate each smithy's Talk, not its internal Forge entry or
        # quest-specific item trade. Learning Goron restores exactly the composed Talk.
        rows = Byml(self.read_raw(EVENT_SETTINGS)).root
        wrapped = npc_soul_adapter.language_flow_files(
            lambda path: extra[path] if path in extra else self.read_raw(path),
            report['flows'], rows, {'Goron'},
        )
        self.assertEqual(set(wrapped), set(report['flows']))
        for path, raw in wrapped.items():
            with self.subTest(path=path):
                before = {ep.name: ep.main_event.v for ep in parse_flow(extra[path]).flowchart.entry_points}
                after = {ep.name: ep.main_event.v for ep in parse_flow(raw).flowchart.entry_points}
                self.assertEqual(set(after), set(before))
                gate = after['Talk']
                self.assertTrue(gate.name.startswith('RandoLangCheck_'))
                self.assertEqual(case_target(gate, 0).name, before['Talk'].name)
                denied = case_target(gate, 1)
                self.assertEqual(denied.data.params.data['MessageId'],
                                 'EventFlowMsg/Npc_Common_Msg:RandoLang_Goron')
                self.assertIsNone(denied.data.nxt.v)
                self.assertIn(forging_adapter.FORGE_ENTRY, before)
                self.assertEqual(
                    {name: event.name if event else None for name, event in after.items() if name != 'Talk'},
                    {name: event.name if event else None for name, event in before.items() if name != 'Talk'},
                )

    def _run_seed_and_verify(
        self, name: str, full_opts: dict, *, randomize_chests: bool, categories: dict, check_extra=None,
    ):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.game.world_maps import effective_members
        from oot_rando.randomizer import randomizer_core, verify

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / name
            settings = randomizer_core.Settings(
                seed=f'FORGE-TEST-{name}',
                randomize_chests=randomize_chests,
                open_forest=True,
                categories=categories,
                full=full_opts,
            )
            manifest = randomizer_core.generate(NUP, out, settings)
            self.assertEqual(manifest['patch_revision'], randomizer_core.PATCH_REVISION)
            self.assertIn('forging', manifest['skips'])
            self.assertIn('golden_scale_speed', manifest['skips'])

            nup = Nup(NUP)
            try:
                dic = dictionaries(nup)
                members = effective_members(nup)
                inv = verify.output_invariants(nup, members, out, dic)
                self.assertGreater(inv['new_flag_references'], 0)
            finally:
                nup.stream.close()

            report = verify.verify(NUP, out)
            self.assertTrue(report['beatable'])
            self.assertEqual(report.get('forging_parts'), len(forging.COMPONENTS))
            self.assertTrue(report.get('adult_bunny_hood'))

            tracking = json.loads((out / 'tracking.json').read_text(encoding='utf-8'))
            inv = {e['item']: e['hash'] for e in tracking['inventory']}
            cnt = {e['item']: e['hash'] for e in tracking['counters']}
            self.assertEqual(inv.get('Biggoron Membership Card'), str(murmur3('IsGet.Item_ClaimCheck')))
            self.assertIn('RandoCraft.golden_scale', inv)
            self.assertEqual(cnt.get('Tarnished Silver Scale'), str(murmur3('PouchData.Item_Part_SilverScA.StockNum')))

            # Verify Medigoron / Biggoron flows in output (base or .110 variant from manifest)
            romfs = out / 'romfs'
            med_paths = [p for p in manifest['skips']['forging']['flows'] if 'Npc_Goron_Medigoron_Adult' in p]
            self.assertTrue(med_paths)
            med_raw = decompress((romfs / med_paths[0]).read_bytes(), dic)
            med_chart = parse_flow(med_raw).flowchart
            self.assertIn(forging_adapter.FORGE_ENTRY, {ep.name for ep in med_chart.entry_points})
            if check_extra is not None:
                check_extra(manifest, tracking, romfs, dic, sarc)

    def test_end_to_end_standalone_forging_generate_and_verify(self):
        full_opts = dict(
            rando_options.defaults(),
            **rando_options.standalone_forging_overrides(),
            forging_membership_card=True,
        )
        self._run_seed_and_verify(
            'standalone',
            full_opts,
            randomize_chests=False,
            categories=dict.fromkeys(randomizer_core_categories(), False),
        )

    def test_end_to_end_integrated_with_souls_languages_and_traps(self):
        full_opts = dict(
            rando_options.defaults(),
            multi_piece_forging=True,
            forging_membership_card=True,
            forging_cost_tier='normal',
            forging_core_items=True,
            forging_bag_upgrades=True,
            forging_scales=True,
            forging_fairy_spells=True,
            forging_elemental_arrows=True,
            shuffle_chests=True,
            shuffle_scrubs='low',
            shopsanity='2',
            shuffle_npc_souls='named',
            shuffle_languages='four',
            fake_item_traps='some',
        )

        def _check_extra(manifest, _tracking, romfs, dic, sarc):
            big_paths = [p for p in manifest['skips']['forging']['flows'] if 'Npc_Goron_Biggoron_Adult' in p]
            self.assertTrue(big_paths)
            for bp in big_paths:
                big_raw = decompress_path(romfs / bp, dic)
                big_chart = parse_flow(big_raw).flowchart
                talk_ep = next(ep for ep in big_chart.entry_points if ep.name == 'Talk')
                self.assertTrue(talk_ep.main_event.v.name.startswith('RandoLangCheck_'), bp)
            din_sarc = sarc(decompress_path(romfs / 'Pack/Actor/Item_DinFire.pack.zs', dic))
            self.assertIn('Actor/Item_DinFire.engine__actor__ActorParam.bgyml', din_sarc)

        self._run_seed_and_verify(
            'integrated',
            full_opts,
            randomize_chests=False,
            categories=dict.fromkeys(randomizer_core_categories(), False),
            check_extra=_check_extra,
        )

    def test_end_to_end_forging_with_start_inventory_from_pool(self):
        full_opts = dict(
            rando_options.defaults(),
            multi_piece_forging=True,
            forging_membership_card=True,
            forging_core_items=True,
            forging_bag_upgrades=True,
            forging_scales=True,
            forging_fairy_spells=True,
            forging_elemental_arrows=True,
            shuffle_chests=True,
            start_inventory_from_pool={'Bomb Bag': 1, 'Hover Boots': 1},
        )
        self._run_seed_and_verify(
            'start-inv',
            full_opts,
            randomize_chests=False,
            categories=dict.fromkeys(randomizer_core_categories(), False),
        )


def randomizer_core_categories():
    from oot_rando.randomizer import randomizer_core
    return randomizer_core.CATEGORIES


def decompress_path(path: Path, dic):
    from oot_rando.formats.inspect_resources import decompress
    return decompress(path.read_bytes(), dic)


if __name__ == '__main__':
    unittest.main()
