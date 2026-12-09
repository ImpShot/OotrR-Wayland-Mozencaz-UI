"""Unit and integration tests for the 3-choice ``seed_pacing`` option."""
import _src_path  # noqa: F401
import statistics
import unittest

from oot_rando.archipelago.bridge import AP_SKIPPED, to_ap_yaml
from oot_rando.chaos_tester import cpu_worker
from oot_rando.chaos_tester.hardware import discover_default_nup
from oot_rando.chaos_tester.tuner import (
    SPHERE_MODE_FLAT_OPEN,
    SPHERE_MODE_STANDARD,
    sphere_tuning_for_options,
)
from oot_rando.logic import rando_options
from oot_rando.randomizer import full_randomizer, settings_string
from oot_rando.randomizer.full_randomizer import _resolve_pacing_steering, seed_pacing_wave_cap
from oot_rando.randomizer.randomizer_core import Settings, settings_identity


class SeedPacingTests(unittest.TestCase):
    def test_option_schema_and_identity_contracts(self):
        opt = rando_options.BY_NAME['seed_pacing']
        self.assertEqual(opt.default, 'balanced')
        self.assertEqual(opt.allowed(), ('breezy', 'balanced', 'deep'))
        for val in ('breezy', 'balanced', 'deep'):
            self.assertTrue(opt.supported(val))
        self.assertIn('seed_pacing', rando_options.REMAKE_ONLY)
        self.assertEqual(rando_options.UNRECORDED.get('seed_pacing'), 'balanced')
        self.assertIn('seed_pacing', AP_SKIPPED)

        # Default ('balanced') stays unrecorded so frozen seed identities do not drift
        defs = rando_options.defaults()
        self.assertEqual(defs['seed_pacing'], 'balanced')
        self.assertNotIn('seed_pacing', rando_options.recorded(defs))

        # Non-default choices record cleanly and yield distinct seed identities
        ids = set()
        for val in ('breezy', 'balanced', 'deep'):
            s = Settings('pacing-id-seed', randomize_chests=False, full=dict(defs, seed_pacing=val))
            ids.add(settings_identity(s))
            encoded = settings_string.encode(s)
            decoded, _ = settings_string.decode(encoded)
            self.assertEqual(decoded.full['seed_pacing'], val)
        self.assertEqual(len(ids), 3)

        with self.assertRaises(ValueError):
            rando_options.validate(dict(defs, seed_pacing='marathon'))

    def test_ap_yaml_roundtrip_all_pacing_modes(self):
        base = rando_options.preset('everything')
        for val in ('breezy', 'balanced', 'deep'):
            src = dict(base, seed_pacing=val)
            imported, ignored = rando_options.from_ap_yaml(to_ap_yaml(src))
            self.assertEqual(imported, src)
            self.assertEqual(ignored, [])

    def test_wave_caps_and_steering_resolution(self):
        for prog_n in (24, 120, 269, 328):
            for forge in (False, True):
                self.assertIsNone(seed_pacing_wave_cap('deep', prog_n, forging_on=forge))
                breezy_cap = seed_pacing_wave_cap('breezy', prog_n, forging_on=forge)
                bal_cap = seed_pacing_wave_cap('balanced', prog_n, forging_on=forge)
                self.assertIsNotNone(breezy_cap)
                self.assertIsNotNone(bal_cap)
                self.assertLess(breezy_cap, bal_cap)

        # Standalone forging bypasses candidate loops cleanly
        standalone_opts = dict(rando_options.defaults(), **rando_options.standalone_forging_overrides())
        st, cap, max_cands, _ = _resolve_pacing_steering(standalone_opts, 40)
        self.assertIsNone(st)
        self.assertIsNone(cap)
        self.assertEqual(max_cands, 1)

        # CUDA tuning helper tracks all three modes
        self.assertFalse(sphere_tuning_for_options({'seed_pacing': 'deep'}, 200).enabled)
        b_cfg = sphere_tuning_for_options({'seed_pacing': 'breezy', 'key_rings': 'all'}, 200)
        self.assertTrue(b_cfg.enabled)
        self.assertEqual(b_cfg.routing_mode, SPHERE_MODE_FLAT_OPEN)
        bal_cfg = sphere_tuning_for_options({'seed_pacing': 'balanced', 'key_rings': 'all'}, 200)
        self.assertTrue(bal_cfg.enabled)
        self.assertEqual(bal_cfg.routing_mode, SPHERE_MODE_STANDARD)
        self.assertLess(b_cfg.target_spheres, bal_cfg.target_spheres)

    def test_end_to_end_pacing_separates_sphere_depth_deterministically(self):
        nup = discover_default_nup()
        if not nup:
            self.skipTest("OOT_NUP absent")
        cpu_worker.load_world_into_globals(nup)
        base_opts = rando_options.preset('everything')

        # Determinism check on identical seed key
        opts_bal = dict(base_opts, seed_pacing='balanced')
        r1 = full_randomizer.plan(
            cpu_worker._WORLD, opts_bal, cpu_worker._GROUPS, cpu_worker._ENEMIES,
            'pacing-det-0', True, extra=cpu_worker._EXTRA, npcs=cpu_worker._NPCS,
        )
        r2 = full_randomizer.plan(
            cpu_worker._WORLD, opts_bal, cpu_worker._GROUPS, cpu_worker._ENEMIES,
            'pacing-det-0', True, extra=cpu_worker._EXTRA, npcs=cpu_worker._NPCS,
        )
        self.assertEqual(r1['placements'], r2['placements'])

        if nup:
            avgs = {}
            for mode in ('breezy', 'balanced', 'deep'):
                opts_m = dict(base_opts, seed_pacing=mode)
                waves = [
                    len(
                        full_randomizer.plan(
                            cpu_worker._WORLD, opts_m, cpu_worker._GROUPS, cpu_worker._ENEMIES,
                            f'pacing-cmp-{i}', True, extra=cpu_worker._EXTRA, npcs=cpu_worker._NPCS,
                        )['playthrough']
                    )
                    for i in range(4)
                ]
                avgs[mode] = statistics.mean(waves)
            self.assertLess(avgs['breezy'], avgs['balanced'])
            self.assertLessEqual(avgs['balanced'], avgs['deep'])


if __name__ == '__main__':
    unittest.main()
