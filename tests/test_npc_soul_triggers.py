"""NPC souls guard the real map triggers, not only the visible NPCs."""
import _src_path  # noqa: F401
import os
from pathlib import Path
import tempfile
import unittest

from oot_rando.catalog.souls import soul_item, soul_actor
from oot_rando.patching import npc_soul_adapter as npc
from oot_rando.patching import npc_soul_triggers as triggers


class NpcSoulPlanTest(unittest.TestCase):
    def test_exact_introduction_actor_spared_but_rewards_stay_gated(self):
        maps = {npc.INTRO_SARIA_MAP: {'Actors': [
            {'Gyaml': 'Npc_Kokiri_Saria_Child', 'Hash': int(npc.INTRO_SARIA_HASH)},
            {'Gyaml': 'Npc_Kokiri_Saria_Child_OcarinaHolder', 'Hash': 2},
        ]}}
        for path, actor_hash, gyaml in npc.NPC_REWARD_PROXIES:
            maps.setdefault(path, {'Actors': []})['Actors'].append({'Gyaml': gyaml, 'Hash': int(actor_hash)})
        scanned = npc.scan_npcs(maps)
        for mode in ('named', 'all', 'regional'):
            with self.subTest(mode=mode):
                plan = npc.plan_npc_souls(mode, scanned)
                edited = {row['hash']: row for row in plan['edits']}
                self.assertNotIn(npc.INTRO_SARIA_HASH, edited)
                self.assertIn('2', edited)
                for (_, actor_hash, _), family in npc.NPC_REWARD_PROXIES.items():
                    self.assertIn(actor_hash, edited)
                    if mode != 'regional':
                        self.assertEqual(edited[actor_hash]['soul'], 'NPC:' + family)
                requirements = plan['location_requirements']
                self.assertEqual(requirements['LW Gift from Saria'], [
                    soul_item('NPC:Region:KokiriForest' if mode == 'regional' else 'NPC:Saria')])

    def test_regional_scene_gates_even_without_a_placed_actor(self):
        npcs = npc.scan_npcs({'Banc/KokiriForest/kokiri.bcett.byml.zs': {
            'Actors': [{'Gyaml': 'Npc_Kokiri_Saria_Child', 'Hash': 2}]}})
        plan = npc.plan_npc_souls('regional', npcs)
        for check, region in (('Sheik in Crater', 'DeathMountainCrater'), ('Sheik at Colossus', 'DesertColossus')):
            self.assertEqual(plan['location_requirements'][check], [soul_item('NPC:Region:' + region)])

    def test_mode_and_child_castle_skip(self):
        items = [soul_item('NPC:' + name) for name in ('Saria', 'Sheik', 'Zelda', 'Impa')]
        self.assertFalse(triggers.trigger_plan({'shuffle_npc_souls': 'off'}, items))
        opts = {'shuffle_npc_souls': 'named'}
        normal = triggers.trigger_plan(opts, items)
        skip = triggers.trigger_plan(dict(opts, skip_child_zelda=True), items)
        self.assertEqual(set(normal) - set(skip), {'Logic/HyruleCastle_Prefab_941f.logic.module.ainb'})
        self.assertEqual(triggers.nocturne_flag(opts, items), 'IsGet.' + soul_actor(soul_item('NPC:Sheik')))


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
class NpcSoulTriggerNupTest(unittest.TestCase):
    def test_native_soul_gates_keep_their_one_shot_conditions(self):
        import ainb
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching import child_castle_skip, story_fixes

        game = Nup(os.environ['OOT_NUP'])
        self.addCleanup(game.stream.close)
        members = effective_members(game)
        items = [soul_item('NPC:' + name) for name in ('Saria', 'Sheik', 'Zelda', 'Impa')]
        flags = triggers.trigger_plan({'shuffle_npc_souls': 'named'}, items)
        for path, flag in flags.items():
            with self.subTest(path=path):
                stem = path.split('/')[-1].removesuffix('.logic.module.ainb')
                _, index, initial_sources = triggers.GATES[stem]
                raw = game.read(members[path])
                if path == child_castle_skip.SARIA_MODULE:
                    raw, _ = child_castle_skip.saria_waits_for_deku_tree(raw)
                if path == story_fixes.PRELUDE_MODULE:
                    raw, _ = story_fixes.prelude_on_forest_medallion(raw)
                before = ainb.AINB.from_binary(raw).as_dict()['Nodes']
                patched = triggers.patch_trigger(raw, path, flag)
                after = ainb.AINB.from_binary(patched).as_dict()['Nodes']
                reader = after[len(before)]
                self.assertEqual(reader['Name'], 'HoldGameDataGetBoolSimple')
                self.assertEqual(reader['Parameters']['Inputs']['String'][0]['Default Value'], flag)
                gate = after[index] if len(initial_sources) > 1 else after[-1]
                sources = gate['Parameters']['Inputs']['Bool'][0]['Sources']
                self.assertEqual(tuple((s['Node Index'], s['Output Index']) for s in sources),
                                 initial_sources + ((len(before), 0),))
                self.assertEqual(gate['Parameters']['Inputs']['Bool'][1]['Default Value'], False)
                for i, original in enumerate(before):
                    if i != index:
                        self.assertEqual(after[i], original)

    def test_full_seed_skip_and_npc_souls_compose_and_replay(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import Byml, decompress, dictionaries
        from oot_rando.logic import rando_options
        from oot_rando.patching.qol_patches import LINK_HOUSE_EXIT, flow_path
        from oot_rando.randomizer import randomizer_core, verify

        # This checks the native house/actor patches, not the Door of Time
        # placement constraint (the versioned seed changes with the generator).
        opts = dict(rando_options.preset('ap_defaults'), shuffle_npc_souls='named',
                    shuffle_song_items='any', auto_skip_cutscenes=True, skip_child_zelda=True,
                    open_door_of_time=True)
        settings = randomizer_core.Settings('npc-trigger-regression', randomize_chests=False,
                                            skip_locked_cutscenes=True, full=opts)
        game = Path(os.environ['OOT_NUP'])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'seed'
            manifest = randomizer_core.generate(game, out, settings)
            self.assertNotIn(flow_path(LINK_HOUSE_EXIT), manifest['files'])
            story = manifest['skips']['story_fixes']
            self.assertEqual(story['npc_soul_triggers']['Logic/SacredForestMeadow_Child_Prefab_bbc3.logic.module.ainb'],
                             'IsGet.' + soul_actor(soul_item('NPC:Saria')))
            self.assertNotIn('Logic/HyruleCastle_Prefab_941f.logic.module.ainb', story['npc_soul_triggers'])
            native = Nup(game)
            self.addCleanup(native.stream.close)
            d = dictionaries(native)
            for (path, actor_hash, gyaml), family in npc.NPC_REWARD_PROXIES.items():
                root = Byml(decompress((out / 'romfs' / path).read_bytes(), d)).root
                actor = next(a for a in root['Actors'] if str(a.get('Hash')) == actor_hash)
                self.assertEqual(actor['Gyaml'], gyaml)
                self.assertEqual(actor['Presence']['FlagName'], 'IsGet.' + soul_actor(soul_item('NPC:' + family)))
            house = Byml(decompress((out / 'romfs' / npc.INTRO_SARIA_MAP).read_bytes(), d)).root
            intro = next(a for a in house['Actors'] if str(a.get('Hash')) == npc.INTRO_SARIA_HASH)
            # With auto_skip_cutscenes=True, Dm_Kokiri_0045 is skipped so intro Saria is
            # gated on Saria's NPC Soul instead of standing un-interactable in Kokiri Forest.
            self.assertEqual(intro['Presence']['FlagName'], 'IsGet.' + soul_actor(soul_item('NPC:Saria')))
            verification = verify.verify(game, out)
            self.assertTrue(verification['beatable'])
            self.assertEqual(verification['npc_soul_triggers'], len(story['npc_soul_triggers']))
