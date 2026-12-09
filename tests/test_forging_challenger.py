"""Adversarial Gate 2 challenger regression tests for Multi-Piece Smithy Forging."""
import _src_path  # noqa: F401
import copy
import os
import unittest
from collections import Counter

import ainb

from oot_rando.catalog import forging
from oot_rando.catalog.hashing import murmur3
from oot_rando.formats.evfl_tools import case_target, parse_flow
from oot_rando.formats.inspect_resources import Byml
from oot_rando.game.extra_sources import event_paths
from oot_rando.game.remake_world import STATIC_TIER_SOURCES
from oot_rando.logic import rando_options
from oot_rando.logic.world import World
from oot_rando.patching import ap_mailbox, fake_traps, forging_adapter, golden_scale_speed, npc_soul_adapter
from oot_rando.patching.qol_patches import EVENT_SETTINGS
from oot_rando.randomizer import full_randomizer
from oot_rando.tracker import auto_tracker, game_overlay

NUP = os.environ.get('OOT_NUP')


def _trace_reachable(chart, start_ev, eps=None):
    visited = set()
    stack = [start_ev]
    while stack:
        ev = stack.pop()
        if ev is None or ev.name in visited:
            continue
        visited.add(ev.name)
        d = ev.data
        if eps is not None and type(d).__name__ in ('SubFlowEvent', 'SubFlowSwitchEvent'):
            if d.res_flowchart_name == '' and d.entry_point_name in eps:
                stack.append(eps[d.entry_point_name].main_event.v)
        if type(d).__name__ == 'ForkEvent':
            for f in d.forks:
                if f and f.v:
                    stack.append(f.v)
            if d.join and d.join.v:
                stack.append(d.join.v)
        nxt = getattr(d, 'nxt', None)
        if nxt is not None and nxt.v is not None:
            stack.append(nxt.v)
        cases = getattr(d, 'cases', None)
        if cases:
            for tgt in cases.values():
                if tgt is not None and tgt.v is not None:
                    stack.append(tgt.v)
    return visited


class ForgingChallengerTrackerBoundaryTests(unittest.TestCase):
    def test_wallet_tier_boundaries_and_consumed_stock_clearing(self):
        self.assertEqual(forging.wallet_tier(200), 0)
        self.assertEqual(forging.wallet_tier(201), 1)
        self.assertEqual(forging.wallet_tier(500), 1)
        self.assertEqual(forging.wallet_tier(501), 2)

        opts_norm = dict(
            rando_options.defaults(),
            multi_piece_forging=True,
            forging_cost_tier='normal',
            forging_membership_card=True,
        )
        opts_high = dict(opts_norm, forging_cost_tier='high')

        snap = {
            'bool': {
                murmur3('IsGet.Item_Part_SilverScA'): True,
                murmur3('IsGet.Item_Part_SilverScB'): True,
                murmur3('RandoCraft.silver_scale'): True,
                murmur3('IsGet.Item_Scale_Silver'): True,
                murmur3('IsGet.Item_Part_GoldScA'): True,
                murmur3('IsGet.Item_Part_GoldScB'): True,
                murmur3('IsGet.Item_Part_GoldScC'): True,
                murmur3('IsGet.Item_ClaimCheck'): False,
            },
            'int': {
                murmur3('PouchData.Item_Part_SilverScA.StockNum'): 0,
                murmur3('PouchData.Item_Part_SilverScB.StockNum'): 0,
                murmur3('PouchData.Item_Part_GoldScA.StockNum'): 1,
                murmur3('PouchData.Item_Part_GoldScB.StockNum'): 1,
                murmur3('PouchData.Item_Part_GoldScC.StockNum'): 1,
            },
        }
        counts, known, _ = auto_tracker.resolve_snapshot_inventory(
            snap, {'checks': {}, 'inventory': []}, manifest={'options': opts_norm},
        )
        self.assertNotIn('Tarnished Silver Scale', counts)
        self.assertIn('Tarnished Silver Scale', known)
        prog = auto_tracker.resolve_forging_progress(snap, options=opts_norm, counts=counts)
        self.assertEqual(prog['crafted_recipes'], ['silver_scale'])
        self.assertEqual(prog['held_count'], 3)
        gold_row = next(r for r in prog['ready_to_forge'] if r['id'] == 'golden_scale')
        self.assertFalse(gold_row['ready_now'])
        self.assertIn('Membership Card', gold_row['waiting_reasons'])
        self.assertIn('Adult Wallet (500)', gold_row['waiting_reasons'])

        # 500r normal (Wallet 1 OK) vs 800r high (requires Wallet 2)
        w1_counts = {
            'Gilded Scale Plate': 1,
            'Zora River Pearl': 1,
            'Abyssal Buoyancy Core': 1,
            'Progressive Scale': 1,
            'Progressive Wallet': 1,
            'Claim Check': 1,
            'Rupees': 500,
        }
        sum_norm = game_overlay.forging_overlay_summary(w1_counts, (), options=opts_norm)
        sum_high = game_overlay.forging_overlay_summary(w1_counts, (), options=opts_high)
        self.assertTrue(next(r for r in sum_norm['ready_to_forge'] if r['id'] == 'golden_scale')['ready_now'])
        self.assertFalse(next(r for r in sum_high['ready_to_forge'] if r['id'] == 'golden_scale')['ready_now'])


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class ForgingChallengerWorldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_fixture import scan_world
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.game.world_maps import effective_members

        cls.data = World()
        _, cls.groups, cls.enemies, cls.extra = scan_world()
        cls.nup = Nup(NUP)
        cls.dic = dictionaries(cls.nup)
        cls.members = effective_members(cls.nup)
        cls.sarc = staticmethod(sarc)
        cls.read_raw = staticmethod(
            lambda p: decompress(cls.nup.read(cls.members[p]), cls.dic)
            if p.endswith('.zs') else cls.nup.read(cls.members[p])
        )

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def test_mixed_categories_start_inventory_and_plentiful_minimal(self):
        cases = [
            ('standalone-bags-only', {
                **rando_options.standalone_forging_overrides(),
                'forging_bag_upgrades': True,
                'forging_scales': False,
                'forging_core_items': False,
                'forging_fairy_spells': False,
                'forging_elemental_arrows': False,
            }),
            ('integ-bags-bow1-plentiful', {
                'multi_piece_forging': True,
                'shuffle_chests': True,
                'forging_bag_upgrades': True,
                'forging_scales': False,
                'forging_core_items': False,
                'forging_fairy_spells': False,
                'forging_elemental_arrows': False,
                'start_inventory_from_pool': {'Bow': 1},
                'item_pool_value': 'plentiful',
            }),
            ('integ-core-bow1-minimal', {
                'multi_piece_forging': True,
                'shuffle_chests': True,
                'forging_bag_upgrades': False,
                'forging_scales': False,
                'forging_core_items': True,
                'forging_fairy_spells': False,
                'forging_elemental_arrows': False,
                'start_inventory_from_pool': {'Bow': 1},
                'item_pool_value': 'minimal',
            }),
            ('standalone-all-scale1', {
                **rando_options.standalone_forging_overrides(),
                'start_inventory_from_pool': {'Progressive Scale': 1},
            }),
        ]
        for label, overrides in cases:
            with self.subTest(case=label):
                opts = rando_options.validate(dict(rando_options.defaults(), **overrides), supported_only=True)
                res = full_randomizer.plan(
                    self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    f'chal-{label}', True, extra=copy.deepcopy(self.extra),
                )
                rep = full_randomizer.replay(
                    self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                    {p['id']: p['item'] for p in res['placements']},
                    extra=copy.deepcopy(self.extra), seed_key=f'chal-{label}',
                )
                self.assertTrue(rep['beatable'])
                self.assertEqual(rep['unreachable'], [])

                active = forging.active_recipes(opts)
                starts = opts.get('start_inventory_from_pool', {})
                expected = [r for r in active if r.additive or starts.get(r.ap_item, 0) < r.tier]
                comp_counts = Counter(p['item'] for p in res['placements'] if forging.is_forging_component(p['item']))
                for r in expected:
                    for c in r.components:
                        self.assertEqual(comp_counts[c], 1, (label, c))

    def test_standalone_multiple_seeds_no_unsplit_leaks(self):
        for seed in ('chal-seed-a', 'chal-seed-b'):
            for card in (True, False):
                with self.subTest(seed=seed, card=card):
                    opts = rando_options.validate(
                        dict(
                            rando_options.defaults(),
                            **rando_options.standalone_forging_overrides(),
                            forging_cost_tier='high',
                            forging_membership_card=card,
                        ),
                        supported_only=True,
                    )
                    ctx = full_randomizer.prepare(
                        self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                        seed, True, extra=copy.deepcopy(self.extra),
                    )
                    craftable = {r.ap_item for r in forging.active_recipes(opts) if not r.additive}
                    for loc in (
                        'DMT Biggoron', 'ZD Diving Minigame', 'LH Adult Fishing',
                        'DMT Great Fairy Reward', 'ZF Great Fairy Reward', 'Colossus Great Fairy Reward',
                        'LH Sun', 'ToT Light Arrows Cutscene', *STATIC_TIER_SOURCES,
                    ):
                        val = ctx.base.get(loc)
                        if loc == 'DMT Biggoron':
                            self.assertEqual(val, 'Biggoron Sword')
                        else:
                            self.assertNotIn(val, craftable, (seed, card, loc, val))
                    res = full_randomizer.plan(
                        self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                        seed, True, extra=copy.deepcopy(self.extra),
                    )
                    rep = full_randomizer.replay(
                        self.data, opts, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                        {p['id']: p['item'] for p in res['placements']},
                        extra=copy.deepcopy(self.extra), seed_key=seed,
                    )
                    self.assertTrue(rep['beatable'])
                    self.assertEqual(rep['unreachable'], [])

    def test_biggoron_evfl_graph_claim_check_persistence_and_lang_wrap(self):
        rows = Byml(self.read_raw(EVENT_SETTINGS)).root
        targets = npc_soul_adapter.language_flow_targets(self.members, rows, {'Goron'})
        starter = npc_soul_adapter.language_starter_params(self.read_raw(npc_soul_adapter.LANGUAGE_STARTER_FLOW))
        paths = event_paths(self.members, 'Npc_Goron_Biggoron_Adult')
        self.assertTrue(paths)
        for path in paths:
            stem = path[len('Event/EventFlow/'):-len('.bfevfl.zs')]
            patched = forging_adapter.patch_smithy_flow(
                stem, self.read_raw(path), forging.RECIPES, cost_tier='high', membership_card=True,
            )
            tribe, entries = targets[path]
            self.assertEqual((tribe, entries), ('Goron', {'Talk'}))
            wrapped = npc_soul_adapter.patch_npc_talk_flow(patched, tribe, entries, starter)
            chart = parse_flow(wrapped).flowchart
            eps = {ep.name: ep for ep in chart.entry_points}
            evs = {ev.name: ev for ev in chart.events}

            for ev in chart.events:
                params = dict(ev.data.params.data) if getattr(ev.data, 'params', None) else {}
                if params.get('Actor') == 'Item_ClaimCheck':
                    self.assertGreaterEqual(int(params.get('Num', 0)), 0)

            talk_start = eps['Talk'].main_event.v
            self.assertTrue(talk_start.name.startswith('RandoLangCheck_'))
            self.assertEqual(talk_start.data.params.data.get('GameDataName'), 'IsGet.Item_Soul_Lang_Goron')
            denied = case_target(talk_start, 1)
            self.assertEqual(_trace_reachable(chart, denied, eps), {denied.name})
            self.assertEqual(str(denied.data.actor.v.identifier), 'Npc_EventStarter')
            reach = _trace_reachable(chart, case_target(talk_start, 0), eps)
            queries = {
                evs[n].data.actor_query.v.v
                for n in reach
                if getattr(getattr(evs[n].data, 'actor_query', None), 'v', None) is not None
            }
            self.assertIn('EventQueryHaveTalked', queries)
            self.assertIn('EventQueryIsOnRecentTalkFlag', queries)
            self.assertTrue(any(n.startswith('RF_OpenForge_') for n in reach))
            self.assertIn(eps[forging_adapter.FORGE_ENTRY].main_event.v.name, reach)

            # The quest-specific trade entry isn't registered as a native Talk.
            s11_reach = _trace_reachable(chart, eps['SubEvent_GetSwordBigGoron_Step11'].main_event.v, eps)
            self.assertIn('Event123', s11_reach)

    def test_ainb_swim_walk_roundtrip_and_child_freeze_composition(self):
        extra = {}
        child_orig = self.read_raw(fake_traps.CHILD_PACK)
        extra[fake_traps.CHILD_PACK] = fake_traps.enable_child_freeze(child_orig)
        golden_scale_speed.apply(extra, self.read_raw, adult_bunny_hood=True)

        for pack_path in golden_scale_speed.PLAYER_PACKS:
            files = dict(self.sarc(extra[pack_path]))
            swim_doc = ainb.AINB.from_binary(files[golden_scale_speed.SWIM_AINB]).as_dict()
            rt_swim = ainb.AINB.from_binary(ap_mailbox.ainb_to_binary(swim_doc)).as_dict()
            self.assertEqual(rt_swim.get('Version'), 0x408)
            self.assertIn('Unknown Section 0x58', rt_swim)
            self.assertIs(rt_swim.get('Has Section 0x6C'), True)
            self.assertFalse(
                any(n.get('Name') == golden_scale_speed.FORBIDDEN_SPEED_RATE_NODE for n in rt_swim['Nodes']),
            )
            for idx in golden_scale_speed.SWIM_ACTIVE_NODES:
                children = [rt_swim['Nodes'][p['Node Index']] for p in rt_swim['Nodes'][idx]['Plugs']['Child']]
                sels = [c for c in children if c.get('Node Type') == 'Element_BoolSelector']
                self.assertEqual(len(sels), 1)
                true_node = rt_swim['Nodes'][sels[0]['Plugs']['Child'][0]['Node Index']]
                false_node = rt_swim['Nodes'][sels[0]['Plugs']['Child'][1]['Node Index']]
                self.assertEqual(true_node['Name'], 'ExecutePhysicsCctSetForwardSpeedMps')
                self.assertEqual(false_node['Name'], 'ExecuteGenericDummyAction')

            walk_doc = ainb.AINB.from_binary(files[golden_scale_speed.WALK_AINB]).as_dict()
            rt_walk = ainb.AINB.from_binary(ap_mailbox.ainb_to_binary(walk_doc)).as_dict()
            has_bunny = any(
                n.get('Name') == 'QueryGetNonStructGameDataBool'
                and any(
                    p.get('Default Value') == 'RandoCraft.adult_bunny_hood'
                    for p in n.get('Parameters', {}).get('Inputs', {}).get('String', ())
                )
                for n in rt_walk['Nodes']
            )
            if pack_path == golden_scale_speed.ADULT_PACK:
                self.assertTrue(has_bunny)
            else:
                self.assertFalse(has_bunny)


if __name__ == '__main__':
    unittest.main()
