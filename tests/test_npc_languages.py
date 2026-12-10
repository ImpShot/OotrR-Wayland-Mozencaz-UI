"""Verify language gates on the real registered NPC interactions."""
import os
from pathlib import Path
import tempfile
import unittest

import _src_path  # noqa: F401

from oot_rando.catalog.souls import FLAG_PREFIX, soul_actor, soul_item
from oot_rando.formats.evfl_tools import case_target, event_params_of, parse_flow
from oot_rando.patching import npc_soul_adapter as npc

PREFIX = 'Event/EventFlow/'
SUFFIX = '.bfevfl.zs'


class NpcLanguagePlanTest(unittest.TestCase):
    def test_selects_npc_talk_rows_not_story_or_proximity(self):
        def row(name, entry, component):
            return {'__RowId': name, 'EntryPointName': entry,
                    'FlowchartFileName': 'Work/Event/EventFlow/Npc_Kokiri_Saria_Child.evfc',
                    'EventSettingComponentList': f'Work/Event/EventSetting/{component}.a.gyml'}

        result = npc.language_talk_entries([
            row('Npc_Kokiri_Saria_Child_D_T', 'Talk', 'NPCTalkNoPause'),
            row('Npc_Kokiri_Saria_Child_C1_T', 'StoryComplete_NearActorsTalk', 'NPCGatherTalkNoPause'),
            row('Npc_Kokiri_Saria_Child_C2_N', 'Near', 'NPCNear'),
            row('Npc_Kokiri_Saria_Child_RestrictedDoor', 'CheckRestrictedDoor', 'NPCTalkNoPause'),
            row('KokiriForest_StopInFrontOfLinkHouse', 'KokiriForest_StopInFrontOfLinkHouse', 'NPCTalkNoPause'),
        ])
        self.assertEqual(dict(result), {
            PREFIX + 'Npc_Kokiri_Saria_Child' + SUFFIX: {'Talk', 'StoryComplete_NearActorsTalk'},
        })

    def test_solver_cannot_place_a_language_behind_its_own_dialogue(self):
        from oot_rando.logic.rules import Logic
        from oot_rando.logic.world import World

        plan = npc.plan_languages('four')
        logic = Logic(World(), extra_exit_requirements=plan['exit_requirements'],
                      extra_location_requirements=plan['location_requirements'])
        state = logic.new_state({'Ocarina': 1, 'Eponas Song': 1, 'Gerudo Membership Card': 1})
        state.tod['adult'] = True
        checks = [
            (dict(logic.regions['Lon Lon Ranch']['events'])['Epona'], 'Hylian'),
            (dict(logic.regions['Gerudo Fortress']['events'])['GF Gate Open'], 'Gerudo'),
            (dict(logic.regions['Gerudo Fortress']['exits'])['Gerudo Training Ground Lobby'], 'Gerudo'),
        ]
        for rule, tribe in checks:
            with self.subTest(tribe=tribe, rule=rule):
                self.assertFalse(rule(state, state.counts, 'adult'))
                self.assertTrue(rule(state, {**state.counts, soul_item('Lang:' + tribe): 1}, 'adult'))


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
class NpcLanguageNupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members

        cls.nup_path = Path(os.environ['OOT_NUP'])
        cls.game = Nup(cls.nup_path)
        cls.addClassCleanup(cls.game.stream.close)
        cls.members = effective_members(cls.game)
        cls.dictionary = dictionaries(cls.game)

    @classmethod
    def raw(cls, path):
        from oot_rando.formats.inspect_resources import decompress
        return decompress(cls.game.read(cls.members[path]), cls.dictionary)

    def verify_gates(self, raw, original, tribe, entries):
        after = parse_flow(raw).flowchart
        before = parse_flow(original).flowchart
        old = {entry.name: entry.main_event.v.name for entry in before.entry_points if entry.main_event.v}
        changed = {}
        flag = FLAG_PREFIX + soul_actor(soul_item('Lang:' + tribe))
        for entry in after.entry_points:
            event = entry.main_event.v
            if entry.name not in entries:
                self.assertEqual(event.name if event else None, old.get(entry.name))
                continue
            self.assertTrue(event.name.startswith('RandoLangCheck_'))
            self.assertEqual(event.data.actor_query.v.v, 'EventQueryIsGameDataBool')
            self.assertEqual(event_params_of(event), {'GameDataName': flag, 'Index': -1})
            self.assertEqual(case_target(event, 0).name, old[entry.name])
            blocked = case_target(event, 1)
            self.assertEqual(str(blocked.data.actor.v.identifier), 'Npc_EventStarter')
            self.assertEqual(blocked.data.actor.v.params.data['ExceptionalBindType'], 1)
            self.assertEqual(blocked.data.actor_action.v.v, 'EventTalk')
            self.assertEqual(event_params_of(blocked)['MessageId'],
                             'EventFlowMsg/Npc_Common_Msg:' + npc.language_message_label(tribe))
            self.assertIsNone(blocked.data.nxt.v)
            changed[entry.name] = event.name
        self.assertEqual(set(changed), entries)

    def test_native_talk_schedules_cover_all_tribes_and_variant(self):
        from oot_rando.formats.inspect_resources import Byml
        from oot_rando.patching.qol_patches import EVENT_SETTINGS

        rows = Byml(self.raw(EVENT_SETTINGS)).root
        entries = npc.language_talk_entries(rows)
        output = npc.language_flow_files(self.raw, self.members, rows, set(npc.LANGUAGES))
        self.assertEqual({npc.flow_tribe_of(path) for path in output}, set(npc.LANGUAGES))
        for name, talks in {
            'Npc_Hylia_002_Adult': {'Talk', 'NearActorsTalk', 'SageOfForest_IsAfter_Step03_Exp_NearActorsTalk'},
            'Npc_Hylia_024': {'Talk', 'Completed_Talk'},  # Subflow-only, no speaker in original.
            'Npc_SkullChild_001': {'Talk'},  # Hylian despite not having the tribe prefix.
            'MiniGame_Fishing': {'Step01_Adult_Talk', 'Step01_Child_Talk'},
            'MiniGame_HitTarget': {'Ready_Npc_Hylia_019_Shop_Child_Talk'},
            'Npc_Goron_002_Child': {'StoneOfFire_IsCompleted_Talk'},
            'Npc_Kokiri_Saria_Child': {'Talk', 'Meet_DekuTree_IsAfter_Step01_Exp_Talk'},
            'Npc_Gerudo_001': {'Talk_Meeting'},
            'Npc_Zora_KingZora_child': {'IrregularTalk'},
        }.items():
            self.assertLessEqual(talks, entries[PREFIX + name + SUFFIX])
        dampe_variant = PREFIX + 'Npc_Hylia_Dampe_001.110' + SUFFIX
        self.assertIn(dampe_variant, output)
        self.assertNotIn('Talk_TakeOffHat', entries[PREFIX + 'MiniGame_Fishing' + SUFFIX])
        self.assertNotIn('MiniGame_HitTarget_GiveupTalk', entries[PREFIX + 'MiniGame_HitTarget' + SUFFIX])
        self.assertIn(PREFIX + 'Npc_Kokiri_Mido_Child' + SUFFIX, output)
        self.assertIn(PREFIX + 'Npc_Hylia_021_Shop_Child' + SUFFIX, output)
        saria = PREFIX + 'Npc_Kokiri_Saria_Child' + SUFFIX
        self.assertNotIn('KokiriForest_StopInFrontOfLinkHouse', entries[saria])
        for path, raw in output.items():
            with self.subTest(path=path):
                self.verify_gates(raw, self.raw(path), npc.flow_tribe_of(path),
                                  entries[path.replace('.110.bfevfl.zs', '.bfevfl.zs')])

    def test_generated_seeds_compose_and_only_gate_active_languages(self):
        from oot_rando.catalog.hashing import murmur3
        from oot_rando.formats import msbt
        from oot_rando.formats.inspect_resources import Byml, decompress, sarc
        from oot_rando.logic import rando_options
        from oot_rando.patching.soul_adapter import GAMEDATA
        from oot_rando.randomizer import randomizer_core, verify

        hylian = PREFIX + 'Npc_Hylia_002_Adult' + SUFFIX
        kokiri = PREFIX + 'Npc_Kokiri_003_Child' + SUFFIX
        for mode in ('four', 'all'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / 'seed'
                options = dict(rando_options.preset('ap_defaults'), shuffle_languages=mode,
                               shuffle_npc_souls='named', auto_skip_cutscenes=True, skip_child_zelda=True)
                settings = randomizer_core.Settings('language-schedule-' + mode, randomize_chests=False,
                                                    skip_locked_cutscenes=True, full=options)
                manifest = randomizer_core.generate(self.nup_path, out, settings)
                self.assertIn(hylian, manifest['files'])
                self.assertNotIn(PREFIX + 'Dm_Kokiri_0045' + SUFFIX, manifest['files'])

                def patched(path):
                    return decompress((out / 'romfs' / path).read_bytes(), self.dictionary)

                patched_hylian = parse_flow(patched(hylian)).flowchart
                self.assertTrue(next(e for e in patched_hylian.entry_points if e.name == 'NearActorsTalk')
                                .main_event.v.name.startswith('RandoLangCheck_'))
                kokiri_bytes = patched(kokiri) if kokiri in manifest['files'] else self.raw(kokiri)
                self.assertEqual(any(e.name.startswith('RandoLangCheck_')
                                     for e in parse_flow(kokiri_bytes).flowchart.events), mode == 'all')
                flags = {b['Hash']: b for b in Byml(patched(GAMEDATA)).root['Data']['Bool']}
                archive = sarc(patched('Mals/EUfr.Product.110.sarc.zs'))
                messages = msbt.load(archive[npc.COMMON_MSG_FILE])
                for tribe in npc.LANGUAGES:
                    active = tribe in npc.active_languages(mode)
                    actor = soul_actor(soul_item('Lang:' + tribe))
                    flag = murmur3(FLAG_PREFIX + actor)
                    self.assertEqual(flag in flags, active)
                    self.assertEqual(messages.get(npc.language_message_label(tribe)) is not None, active)
                    if active:
                        self.assertFalse(flags[flag]['DefaultValue'])
                verdict = verify.verify(self.nup_path, out)
                self.assertTrue(verdict['beatable'])
                self.assertGreater(verdict['language_talk_entries'], 300)
