"""Developer check: build seeds with the counted bridge / Ganon's Boss Key goals, then verify them.

Writes each seed under ``build/goal_check/<name>`` (git-ignored) and replays it with
``randomizer.verify``. Prints one line per seed; any failure prints its traceback.

    python tools/goal_seed_check.py GAME.nup
"""
import sys
import traceback
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

CASES = {
    'tokens-medallions': {'bridge': 'tokens', 'bridge_tokens': 20, 'tokensanity': 'all',
                          'shuffle_ganon_bosskey': 'medallions', 'ganon_bosskey_medallions': 3},
    'random-overworld': {'bridge': 'random', 'shuffle_ganon_bosskey': 'overworld'},
    'hearts-hearts': {'bridge': 'hearts', 'bridge_hearts': 8, 'shuffle_ganon_bosskey': 'hearts',
                      'ganon_bosskey_hearts': 10, 'shuffle_boss_rewards': True},
}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    from oot_rando.logic import rando_options
    from oot_rando.randomizer.randomizer_core import Settings, generate
    from oot_rando.randomizer.verify import verify
    nup, failed = Path(argv[0]), 0
    for name, overrides in CASES.items():
        out = ROOT / 'build' / 'goal_check' / name
        if out.exists():
            import shutil
            shutil.rmtree(out)
        try:
            options = dict(rando_options.preset('ap_defaults'), **overrides)
            settings = Settings.from_dict({'seed': 'goal-' + name, 'randomize_chests': False, 'full': options})
            generate(nup, out, settings)
            result = verify(nup, out)
            print(f'{name}: generated and verified (beatable={result.get("beatable")})')
        except Exception:     # noqa: BLE001 - report every case
            failed += 1
            print(f'{name}: FAILED')
            traceback.print_exc()
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
