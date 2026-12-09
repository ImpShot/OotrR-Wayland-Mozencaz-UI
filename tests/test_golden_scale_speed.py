"""Tests for Golden Scale swim speed and Adult Bunny Hood land speed AINB patches."""
import _src_path  # noqa: F401
import os
import unittest

import ainb

from oot_rando.patching import fake_traps, golden_scale_speed

NUP = os.environ.get('OOT_NUP')


def _read_inputs(node: dict) -> dict[str, object]:
    out = {}
    for ptype, plist in ((node.get('Parameters') or {}).get('Inputs') or {}).items():
        for p in plist:
            out[p['Name']] = p.get('Default Value')
    return out


def _linked_child_nodes(nodes: list[dict], parent: dict) -> list[dict]:
    plugs = (parent.get('Plugs') or {}).get('Child') or ()
    return [nodes[p['Node Index']] for p in plugs]


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class GoldenScaleSpeedGameTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def test_swim_ainb_patch_all_three_player_packs(self):
        extra = {}
        report = golden_scale_speed.apply(extra, self.read_raw, adult_bunny_hood=False)
        self.assertEqual(set(report['swim_packs']), set(golden_scale_speed.PLAYER_PACKS))
        self.assertEqual(report['walk_packs'], [])
        self.assertAlmostEqual(report['dive_depth'], 9.0, places=4)

        for pack_path in golden_scale_speed.PLAYER_PACKS:
            files = dict(self.sarc(extra[pack_path]))
            doc = ainb.AINB.from_binary(files[golden_scale_speed.SWIM_AINB]).as_dict()
            self.assertEqual(doc.get('Version'), 0x408)
            self.assertIn('Unknown Section 0x58', doc)
            self.assertIs(doc.get('Has Section 0x6C'), True)
            nodes = doc['Nodes']

            for idx in golden_scale_speed.SWIM_ACTIVE_NODES:
                children = _linked_child_nodes(nodes, nodes[idx])
                selectors = [c for c in children if c.get('Node Type') == 'Element_BoolSelector']
                self.assertEqual(len(selectors), 1, f'{pack_path} node {idx}')
                sel = selectors[0]
                q_idx = sel['Parameters']['Inputs']['Bool'][0]['Node Index']
                q_inputs = _read_inputs(nodes[q_idx])
                self.assertEqual(q_inputs.get('GameDataFullName'), 'IsGet.Item_Scale_Gold')
                self.assertIs(q_inputs.get('IsDirect'), False)
                self.assertEqual(q_inputs.get('GameDataIndex'), -1)

                true_child = nodes[sel['Plugs']['Child'][0]['Node Index']]
                false_child = nodes[sel['Plugs']['Child'][1]['Node Index']]
                self.assertEqual(true_child['Name'], 'ExecutePhysicsCctSetForwardSpeedMps')
                self.assertEqual(false_child['Name'], 'ExecuteGenericDummyAction')

                clamp_idx = true_child['Parameters']['Inputs']['Float'][0]['Node Index']
                clamp_node = nodes[clamp_idx]
                self.assertEqual(clamp_node['Name'], 'QueryMathClampUnderMax')
                clamp_inputs = {p['Name']: p for p in clamp_node['Parameters']['Inputs']['Float']}
                self.assertAlmostEqual(
                    float(clamp_inputs['Max']['Default Value']),
                    golden_scale_speed.SWIM_MAX_SPEED_MPS[idx],
                    places=4,
                )

                mul_node = nodes[clamp_inputs['F32']['Node Index']]
                self.assertEqual(mul_node['Name'], 'QueryMathMulF32')
                mul_inputs = {p['Name']: p for p in mul_node['Parameters']['Inputs']['Float']}
                self.assertAlmostEqual(
                    float(mul_inputs['InputB']['Default Value']),
                    golden_scale_speed.SWIM_SPEED_MULT,
                    places=4,
                )
                get_node = nodes[mul_inputs['InputA']['Node Index']]
                self.assertEqual(get_node['Name'], 'QueryPhysicsCctGetForwardSpeedMps')

            # Regression guard: never write SideSpeedRate/VerticalSpeedRate (causes 45 deg leftward veer in Lake Hylia)
            self.assertFalse(
                any(n.get('Name') == golden_scale_speed.FORBIDDEN_SPEED_RATE_NODE for n in nodes),
                f'{pack_path} swim AINB must not use {golden_scale_speed.FORBIDDEN_SPEED_RATE_NODE}',
            )

            with self.assertRaises(ValueError):
                golden_scale_speed.patch_swim_ainb(files[golden_scale_speed.SWIM_AINB])

    def test_gold_scale_dive_depth_preserved(self):
        pack_raw = self.read_raw(golden_scale_speed.GOLD_SCALE_PACK)
        self.assertAlmostEqual(golden_scale_speed.check_gold_scale_dive_depth(pack_raw), 9.0, places=4)

    def test_adult_bunny_hood_walk_ainb_only_in_adult_pack(self):
        extra = {}
        report = golden_scale_speed.apply(extra, self.read_raw, adult_bunny_hood=True)
        self.assertEqual(report['walk_packs'], [golden_scale_speed.ADULT_PACK])

        adult_files = dict(self.sarc(extra[golden_scale_speed.ADULT_PACK]))
        doc = ainb.AINB.from_binary(adult_files[golden_scale_speed.WALK_AINB]).as_dict()
        self.assertEqual(doc.get('Version'), 0x408)
        self.assertIn('Unknown Section 0x58', doc)
        self.assertIs(doc.get('Has Section 0x6C'), True)
        nodes = doc['Nodes']
        root_children = _linked_child_nodes(nodes, nodes[1])
        selectors = [c for c in root_children if c.get('Node Type') == 'Element_BoolSelector']
        self.assertEqual(len(selectors), 1)
        sel = selectors[0]
        q_idx = sel['Parameters']['Inputs']['Bool'][0]['Node Index']
        q_inputs = _read_inputs(nodes[q_idx])
        self.assertEqual(q_inputs.get('GameDataFullName'), 'RandoCraft.adult_bunny_hood')
        self.assertIs(q_inputs.get('IsDirect'), False)
        self.assertEqual(q_inputs.get('GameDataIndex'), -1)

        true_child = nodes[sel['Plugs']['Child'][0]['Node Index']]
        false_child = nodes[sel['Plugs']['Child'][1]['Node Index']]
        self.assertEqual(true_child['Name'], 'ExecutePhysicsCctSetForwardSpeedMps')
        self.assertEqual(false_child['Name'], 'ExecuteGenericDummyAction')
        clamp_node = nodes[true_child['Parameters']['Inputs']['Float'][0]['Node Index']]
        self.assertEqual(clamp_node['Name'], 'QueryMathClampUnderMax')
        clamp_inputs = {p['Name']: p for p in clamp_node['Parameters']['Inputs']['Float']}
        self.assertAlmostEqual(float(clamp_inputs['Max']['Default Value']), golden_scale_speed.WALK_MAX_SPEED_MPS, places=4)
        mul_node = nodes[clamp_inputs['F32']['Node Index']]
        self.assertEqual(mul_node['Name'], 'QueryMathMulF32')
        mul_inputs = {p['Name']: p for p in mul_node['Parameters']['Inputs']['Float']}
        self.assertAlmostEqual(float(mul_inputs['InputB']['Default Value']), golden_scale_speed.WALK_SPEED_MULT, places=4)
        self.assertEqual(nodes[mul_inputs['InputA']['Node Index']]['Name'], 'QueryPhysicsCctGetForwardSpeedMps')
        self.assertFalse(any(n.get('Name') == golden_scale_speed.FORBIDDEN_SPEED_RATE_NODE for n in nodes))

        for non_adult in ('Pack/Actor/Player_Base.pack.zs', 'Pack/Actor/Player_Child.pack.zs'):
            orig_walk = dict(self.sarc(self.read_raw(non_adult)))[golden_scale_speed.WALK_AINB]
            patched_walk = dict(self.sarc(extra[non_adult]))[golden_scale_speed.WALK_AINB]
            self.assertEqual(patched_walk, orig_walk, f'{non_adult} walk module should stay vanilla')

    def test_apply_without_adult_bunny_hood_leaves_walk_untouched(self):
        extra = {}
        golden_scale_speed.apply(extra, self.read_raw, adult_bunny_hood=False)
        orig_walk = dict(self.sarc(self.read_raw(golden_scale_speed.ADULT_PACK)))[golden_scale_speed.WALK_AINB]
        patched_walk = dict(self.sarc(extra[golden_scale_speed.ADULT_PACK]))[golden_scale_speed.WALK_AINB]
        self.assertEqual(patched_walk, orig_walk)

    def test_golden_scale_speed_with_child_freeze_composition(self):
        child_orig = self.read_raw(fake_traps.CHILD_PACK)
        frozen = fake_traps.enable_child_freeze(child_orig)
        both = golden_scale_speed.patch_player_pack(frozen, swim=True, adult_walk=False)
        files = dict(self.sarc(both))
        swim_doc = ainb.AINB.from_binary(files[golden_scale_speed.SWIM_AINB]).as_dict()
        self.assertTrue(
            any(
                _read_inputs(n).get('GameDataFullName') == 'IsGet.Item_Scale_Gold'
                for n in swim_doc['Nodes']
                if n.get('Name') == 'QueryGetNonStructGameDataBool'
            )
        )
        # Child freeze edits remain intact alongside the swim AINB patch.
        orig_files = dict(self.sarc(child_orig))
        frozen_files = dict(self.sarc(frozen))
        changed_by_freeze = [k for k in orig_files if k != golden_scale_speed.SWIM_AINB and frozen_files[k] != orig_files[k]]
        self.assertTrue(changed_by_freeze)
        for k in changed_by_freeze:
            self.assertEqual(files[k], frozen_files[k])


if __name__ == '__main__':
    unittest.main()
