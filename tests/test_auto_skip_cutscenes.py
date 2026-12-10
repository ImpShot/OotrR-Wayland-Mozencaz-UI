"""Unit and full-seed NUP tests for Auto-Skip All Cutscenes (``auto_skip_cutscenes``)."""
import _src_path  # noqa: F401
import os
from pathlib import Path
import tempfile
import unittest

from oot_rando.formats.evfl_tools import links_to, next_events, parse_flow
from oot_rando.formats.inspect_nup import Nup
from oot_rando.formats.inspect_resources import decompress, dictionaries
from oot_rando.game.world_maps import effective_members
from oot_rando.logic import rando_options
from oot_rando.patching import auto_skip_cutscenes
from oot_rando.patching import qol_patches
from oot_rando.patching.qol_patches import DIALOGUE_ACTIONS, EVENT_SETTINGS
from oot_rando.randomizer import randomizer_core, verify

NUP = os.environ.get('OOT_NUP')


class AutoSkipOptionIdentityTest(unittest.TestCase):
    def test_false_default_preserves_seed_identity(self):
        s_default = randomizer_core.Settings(
            'autoskip-id-test', randomize_chests=False, full=rando_options.preset('ap_defaults')
        )
        s_explicit_false = randomizer_core.Settings(
            'autoskip-id-test',
            randomize_chests=False,
            auto_skip_cutscenes=False,
            full=dict(rando_options.preset('ap_defaults'), auto_skip_cutscenes=False),
        )
        s_true = randomizer_core.Settings(
            'autoskip-id-test',
            randomize_chests=False,
            auto_skip_cutscenes=True,
            full=dict(rando_options.preset('ap_defaults'), auto_skip_cutscenes=True),
        )
        self.assertEqual(s_default.to_dict(), s_explicit_false.to_dict())
        self.assertEqual(
            randomizer_core.settings_identity(s_default),
            randomizer_core.settings_identity(s_explicit_false),
        )
        self.assertNotEqual(
            randomizer_core.settings_identity(s_default),
            randomizer_core.settings_identity(s_true),
        )


@unittest.skipUnless(NUP and Path(NUP).is_file(), 'OOT_NUP not set')
class AutoSkipCutscenesNupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nup = Nup(NUP)
        cls.addClassCleanup(cls.nup.stream.close)
        cls.d = dictionaries(cls.nup)
        cls.members = effective_members(cls.nup)
        cls.ev_raw = decompress(cls.nup.read(cls.members[EVENT_SETTINGS]), cls.d)
        cls.tl_ids = frozenset(auto_skip_cutscenes.timeline_cutscene_ids(cls.ev_raw))
        cls.mixed = auto_skip_cutscenes.mixed_quest_entry_map(cls.ev_raw)

    def _raw_flow(self, name: str) -> bytes:
        return decompress(self.nup.read(self.members[f'Event/EventFlow/{name}.bfevfl.zs']), self.d)

    def _assert_open_house(self, seed_dir, manifest):
        self.assertIs(manifest['skips']['link_house_open'], True)
        initial = manifest['start_values']
        house_flags = auto_skip_cutscenes.LINK_HOUSE_START_VALUES
        self.assertEqual({name: initial[name] for name in house_flags}, house_flags)
        self.assertNotIn('Dm_Kokiri_0050_After_Near_End', initial)
        self.assertNotIn('HavePlayedEvent.Dm_Kokiri_0060', initial)
        self.assertNotIn(qol_patches.flow_path(qol_patches.LINK_HOUSE_EXIT), manifest['files'])
        opening = seed_dir / 'romfs' / qol_patches.flow_path('OpeningEvent')
        chart = parse_flow(decompress(opening.read_bytes(), self.d)).flowchart
        marker = next(e for e in chart.events if e.name == 'RandoCollected_Event3')
        flags = {}
        seen, stack = set(), [marker]
        while stack:
            ev = stack.pop()
            if ev.name in seen:
                continue
            seen.add(ev.name)
            if ev.name.startswith('RandoStartValue_'):
                self.assertEqual(ev.data.actor_action.v.v, 'EventTriggerSetGameDataBool'
                                 if type(ev.data.params.data['Value']) is bool else 'EventTriggerSetGameDataInt')
                flags[ev.data.params.data['GameDataName']] = ev.data.params.data['Value']
            stack.extend(next_events(ev))
        self.assertEqual({name: flags[name] for name in house_flags}, house_flags)

    def test_timeline_cutscene_count_and_exclusions(self):
        self.assertEqual(len(self.tl_ids), 85)
        self.assertIn('Dm_Kokiri_0000', self.tl_ids)
        self.assertIn('Dm_Kokiri_0030', self.tl_ids)
        self.assertIn('Dm_Deku_BossIn', self.tl_ids)
        for tl in self.tl_ids:
            self.assertFalse(tl.startswith(('Dm_Ending_', 'Dm_StaffCredit_', 'Dm_Title_')))

    def test_opening_event_bypasses_intro_and_routes_to_skip_cleanup(self):
        patched, rep = auto_skip_cutscenes.patch_flow(
            'OpeningEvent', self._raw_flow('OpeningEvent'), self.tl_ids, self.mixed
        )
        self.assertIsNotNone(rep)
        self.assertIn('Event3:Dm_Kokiri_0000', rep['timelines'])
        self.assertIn('Event5:Dm_Kokiri_0030', rep['timelines'])
        self.assertIn('Event23', rep['skip_checks'])
        self.assertNotIn('RandoAutoFadeIn_Event3', rep.get('fade_ins', []))

        chart = parse_flow(patched).flowchart
        events = {e.name: e for e in chart.events}
        self.assertEqual(events['Event3'].data.actor_action.v.v, 'EventTriggerSetGameDataBool')
        self.assertEqual(dict(events['Event3'].data.params.data)['GameDataName'], 'HavePlayedEvent.Dm_Kokiri_0000')
        self.assertEqual(events['Event5'].data.actor_action.v.v, 'EventTriggerSetGameDataBool')
        self.assertEqual(dict(events['Event5'].data.params.data)['GameDataName'], 'HavePlayedEvent.Dm_Kokiri_0030')
        self.assertEqual(events['Event5'].data.nxt.v.name, 'Event25')
        self.assertEqual(links_to(chart, events['Event23']), [])

    def test_link_house_door_keeps_native_opening_and_fade(self):
        # The real house door starts this flow. Event67 releases the physical door;
        # Event81 must yield while polling, and Event77's timeline owns the fade-in.
        name = qol_patches.LINK_HOUSE_EXIT
        original = self._raw_flow(name)
        for flow_name in (name, name + '.110'):
            patched, report = auto_skip_cutscenes.patch_flow(flow_name, original, self.tl_ids, self.mixed)
            self.assertIsNone(report)
            self.assertEqual(patched, original)
        self.assertNotIn(name, qol_patches.skip_window_candidates(self.ev_raw))
        e = {ev.name: ev for ev in parse_flow(original).flowchart.events}
        self.assertEqual(e['Event67'].data.params.data['GameDataName'], 'KokiriForest_LinkHouseDoor_Open')
        self.assertTrue(e['Event81'].data.params.data['IsWaitEnd'])
        self.assertEqual(e['Event77'].data.params.data['EventName'], 'Dm_Kokiri_0050')
        self.assertEqual(e['Event58'].data.actor_action.v.v, 'EventPlayerWarpToStarterLinkAnchor')

    def test_house_flags_drive_the_native_open_door_and_leave_the_followup_asleep(self):
        import ainb
        from oot_rando.formats.inspect_resources import Byml

        flags = auto_skip_cutscenes.LINK_HOUSE_START_VALUES
        path = 'Logic/Land_Kokiri_House_A_Prefab_5d58.logic.module.ainb'
        nodes = ainb.AINB.from_binary(self.nup.read(self.members[path])).as_dict()['Nodes']

        def plug(node, kind, name):
            return next(x for x in nodes[node]['Parameters']['Inputs'][kind] if x['Name'] == name)

        def sources(node):
            return [(s['Node Index'], s['Output Index']) for s in plug(node, 'Bool', 'BoolMulti')['Sources']]

        self.assertEqual(nodes[3]['Name'], 'ActorLogicEventDoor')
        self.assertEqual(plug(3, 'Bool', 'Logic_Delete')['Node Index'], 5)
        self.assertIn((12, 1), sources(5))
        self.assertIn((13, 0), sources(12))
        self.assertTrue(flags[plug(13, 'String', 'GameDataNameBool')['Default Value']])
        self.assertEqual(nodes[11]['Name'], 'ActorLogicSimpleActor')
        self.assertEqual(plug(11, 'Bool', 'Logic_Create')['Node Index'], 0)
        self.assertIn((1, 0), sources(0))
        self.assertTrue(flags['HavePlayedEvent.' + plug(1, 'String', 'EventName')['Default Value']])
        self.assertEqual(plug(7, 'Bool', 'EventRequestTrigger')['Node Index'], 8)
        self.assertEqual(plug(8, 'Bool', 'BoolMulti')['Node Index'], 9)
        self.assertNotIn(plug(9, 'String', 'GameDataNameBool')['Default Value'], flags)

        map_path = 'Banc/KokiriForest/KokiriForest_Child_Static.bcett.byml.zs'
        kokiri = Byml(decompress(self.nup.read(self.members[map_path]), self.d)).root
        group = next(g for g in kokiri['AiGroups'] if 'Land_Kokiri_House_A_Prefab_5d58' in g['Logic'])
        actors = {a['Hash']: a['Gyaml'] for a in kokiri['Actors']}
        self.assertEqual([actors[r['Reference']] for r in group['References']],
                         ['Obj_Kokiri_Door_A_01', 'EventRequestActor', 'Obj_Kokiri_Door_A_04'])

    def test_legacy_seed_with_auto_skip_opens_house_at_start(self):
        settings = randomizer_core.Settings('auto-skip-house-legacy', randomize_chests=False,
                                            auto_skip_cutscenes=True)
        with tempfile.TemporaryDirectory() as tmp:
            seed_dir = Path(tmp) / 'seed'
            manifest = randomizer_core.generate(NUP, seed_dir, settings)
            self._assert_open_house(seed_dir, manifest)

    def test_boss_intro_keeps_pre_battle_setup_and_runs_boss_appear_skip(self):
        for fname, tl_ev, skip_sw, skip_target in (
            ('Get_StoneOfFire', 'Event6', 'Event245', 'Event75'),
            ('SageOfFire', 'Event315', 'Event73', 'Event145'),
            ('SageOfSpirit', 'Event6', 'Event76', 'Event459'),
            ('Defeat_Ganon', 'Event34', 'Event358', 'Event666'),
        ):
            patched, rep = auto_skip_cutscenes.patch_flow(fname, self._raw_flow(fname), self.tl_ids, self.mixed)
            self.assertIn(skip_sw, rep['skip_checks'])
            chart = parse_flow(patched).flowchart
            events = {e.name: e for e in chart.events}
            self.assertEqual(links_to(chart, events[skip_sw]), [])
            # Verify skip_target (BossAppearSkip_* / BGM setup) is directly reachable after tl_ev
            seen, stack = set(), [events[tl_ev]]
            while stack:
                cur = stack.pop()
                if cur is None or cur.name in seen:
                    continue
                seen.add(cur.name)
                stack.extend(next_events(cur))
            self.assertIn(skip_target, seen)

    def test_fake_choices_resolved_without_cycles_and_interactive_choices_kept(self):
        # Zelda courtyard 4-switch Q&A loop
        patched_zelda, rep_zelda = auto_skip_cutscenes.patch_flow(
            'Dm_HrlCastle_0050', self._raw_flow('Dm_HrlCastle_0050'), self.tl_ids, self.mixed
        )
        self.assertEqual(sorted(rep_zelda['choices']), ['Event100->0', 'Event15->2', 'Event17->3', 'Event53->2'])
        z_chart = parse_flow(patched_zelda).flowchart
        for ev in z_chart.events:
            act = getattr(getattr(ev.data, 'actor_action', None), 'v', None)
            if act is not None:
                self.assertNotIn(act.v, DIALOGUE_ACTIONS)

        # Biggoron trade (Dm_DeathMtTrail_0050) strips non-choice dialogue, keeps ChoiceNumber > 0 prompt, and skips fast-forwarding
        patched_bg, rep_bg = auto_skip_cutscenes.patch_flow(
            'Dm_DeathMtTrail_0050', self._raw_flow('Dm_DeathMtTrail_0050'), self.tl_ids, self.mixed
        )
        self.assertGreater(rep_bg.get('dialogues', 0), 0)
        self.assertNotIn('fast', rep_bg)
        bg_chart = parse_flow(patched_bg).flowchart
        choice_talks = [
            ev for ev in bg_chart.events
            if getattr(getattr(ev.data, 'actor_action', None), 'v', None) is not None
            and ev.data.actor_action.v.v == 'EventTalk'
            and ev.data.params is not None
            and ev.data.params.data.get('ChoiceNumber', 0) > 0
        ]
        self.assertGreaterEqual(len(choice_talks), 1)

        # Dodongo mouth world-gimmick (Dm_DodongoCave_0020) keeps EventRequestActor timings untouched
        raw_dc = self._raw_flow('Dm_DodongoCave_0020')
        patched_dc, rep_dc = auto_skip_cutscenes.patch_flow('Dm_DodongoCave_0020', raw_dc, self.tl_ids, self.mixed)
        self.assertIsNone(rep_dc)
        self.assertEqual(patched_dc, raw_dc)

        # Saria ladder (Dm_Kokiri_0060) strips all dialogue AND fast-forwards waits/cameras
        patched_saria, rep_saria = auto_skip_cutscenes.patch_flow(
            'Dm_Kokiri_0060', self._raw_flow('Dm_Kokiri_0060'), self.tl_ids, self.mixed
        )
        self.assertGreater(rep_saria.get('dialogues', 0), 0)
        self.assertGreater(rep_saria.get('fast', 0), 0)
        s_chart = parse_flow(patched_saria).flowchart
        for ev in s_chart.events:
            act = getattr(getattr(ev.data, 'actor_action', None), 'v', None)
            if act is not None:
                self.assertNotIn(act.v, DIALOGUE_ACTIONS)

    def test_king_zora_scoot_warps_to_anchor_action2_instead_of_staying_in_place(self):
        patched_kz, rep_kz = auto_skip_cutscenes.patch_flow(
            'Dm_Zora_0010', self._raw_flow('Dm_Zora_0010'), self.tl_ids, self.mixed
        )
        self.assertGreater(rep_kz.get('fast', 0), 0)
        kz_chart = parse_flow(patched_kz).flowchart
        ev67 = next(ev for ev in kz_chart.events if ev.name == 'Event67')
        self.assertEqual(ev67.data.actor.v.identifier.name, 'Npc_Zora_KingZora_child')
        self.assertEqual(ev67.data.actor_action.v.v, 'EventAIScheduleWarpToAnchor')
        self.assertEqual(ev67.data.params.data, {
            'AnchorType': 2,
            'ArrivalState': 1,
            'ClothWarpMode': -1,
            'ForceGetUpDuringSleep': True,
            'InstanceName': '',
            'IsWaitEnd': True,
        })

    def test_full_seed_generation_and_verify_with_auto_skip_cutscenes(self):
        full_opts = dict(
            rando_options.preset('ap_defaults'),
            shuffle_song_items='any',
            shuffle_npc_gifts=True,
            shuffle_quest_rewards=True,
            shuffle_boss_rewards=True,
            shuffle_cows=True,
            auto_skip_cutscenes=True,
        )
        settings = randomizer_core.Settings(
            seed='autoskip-full-verify-seed',
            randomize_chests=False,
            open_forest=True,
            skip_locked_cutscenes=True,
            skip_auto_dialogues=True,
            skip_chest_cutscenes=True,
            auto_skip_cutscenes=True,
            full=full_opts,
        )
        with tempfile.TemporaryDirectory() as tmp:
            seed_dir = Path(tmp) / 'seed'
            manifest = randomizer_core.generate(NUP, seed_dir, settings)
            self.assertTrue(manifest['settings']['auto_skip_cutscenes'])
            self.assertTrue(manifest['settings']['full']['auto_skip_cutscenes'])
            self._assert_open_house(seed_dir, manifest)
            self.assertGreaterEqual(len(manifest['skips']['auto_skip_cutscenes']), 190)
            rep = verify.verify(NUP, seed_dir)
            self.assertTrue(rep['beatable'])
            self.assertEqual(rep['auto_skip_flows'], len(manifest['skips']['auto_skip_cutscenes']))

    def test_upgraded_manual_plus_skip_windows_for_dialogue_cutscenes(self):
        # Saria ladder (Dm_Kokiri_0060) and Deku Tree opening (Dm_Kokiri_0075) get safe + skip windows
        flow_names = {
            p[len('Event/EventFlow/'):-len('.bfevfl.zs')]
            for p in self.members
            if p.startswith('Event/EventFlow/') and p.endswith('.bfevfl.zs')
        }
        load_flow, external = qol_patches.skip_window_context(
            lambda p: decompress(self.nup.read(self.members[p]), self.d), flow_names
        )
        for fname in ('Dm_Kokiri_0060', 'Dm_Kokiri_0075'):
            patched, windows = qol_patches.add_skip_windows_with_replay(
                self._raw_flow(fname),
                load_flow=load_flow,
                external_entries=external.get(fname, ()),
                allow_dialogue=True,
            )
            self.assertTrue(any(w.get('closed_dialogue') for w in windows))
            chart = parse_flow(patched).flowchart
            events = {e.name: e for e in chart.events}
            self.assertEqual(events['RandoSkipEnd_2'].data.params.data['FadeInType'], 2)
            close_ev = events['RandoSkipCloseDialog_3']
            self.assertEqual(close_ev.data.actor.v.identifier.name, 'GameSystemActor')
            self.assertEqual(close_ev.data.actor_action.v.v, 'EventCloseMessageDialog')
            fade_ev = events['RandoSkipFadeIn_4']
            self.assertEqual(fade_ev.data.actor.v.identifier.name, 'UISystemActor')
            self.assertEqual(fade_ev.data.actor_action.v.v, 'EventEventFadeIn')
            # Every EventTalk inside Dm_Kokiri_0060 has IsNotOpenIfSkipedMostRecent=True
            if fname == 'Dm_Kokiri_0060':
                talks = [
                    ev for ev in chart.events
                    if getattr(getattr(ev.data, 'actor_action', None), 'v', None) is not None
                    and ev.data.actor_action.v.v == 'EventTalk'
                ]
                self.assertGreater(len(talks), 0)
                self.assertTrue(all(ev.data.params.data['IsNotOpenIfSkipedMostRecent'] is True for ev in talks))

        # Full seed with skip_locked_cutscenes=True, auto_skip_cutscenes=False passes verify()
        settings = randomizer_core.Settings(
            seed='manual-plus-dialogue-windows-verify',
            randomize_chests=False,
            open_forest=True,
            skip_locked_cutscenes=True,
            skip_auto_dialogues=True,
            skip_chest_cutscenes=True,
            auto_skip_cutscenes=False,
            full=rando_options.preset('ap_defaults'),
        )
        with tempfile.TemporaryDirectory() as tmp:
            seed_dir = Path(tmp) / 'seed_manual'
            manifest = randomizer_core.generate(NUP, seed_dir, settings)
            self.assertNotIn('auto_skip_cutscenes', manifest['skips'])
            self.assertNotIn('link_house_open', manifest['skips'])
            self.assertFalse(set(auto_skip_cutscenes.LINK_HOUSE_START_VALUES) & set(manifest['start_values']))
            self.assertIn('Dm_Kokiri_0060', manifest['skips']['cutscene_windows'])
            self.assertIn('Dm_Kokiri_0075', manifest['skips']['cutscene_windows'])
            self.assertGreaterEqual(manifest['skips']['dialogues'].get('cutscene_rows', 0), 10)
            rep = verify.verify(NUP, seed_dir)
            self.assertTrue(rep['beatable'])


if __name__ == '__main__':
    unittest.main()
