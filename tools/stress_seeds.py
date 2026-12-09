"""Developer check: plan many seeds with random settings and check every one of them.

Reads your game once (the world scan), then for each seed:

* draws settings: a preset, then each option changed with probability ``--change`` to another
  supported value (combinations ``rando_options.validate`` refuses are drawn again);
* plans it (``full_randomizer.plan``: the fill, no mod is built). A fill error is a failure
  (``refused`` when the settings leave fewer locations in logic than progression items);
* replays the placements from scratch (``full_randomizer.replay``, an independent sweep, as
  ``verify`` does): not beatable, an enemy soul out of reach, a Door of Time item missing before
  adulthood or, with "all locations reachable", any location out of reach is a failure.

The report (``--report``, text) lists every failure with the settings to reproduce it, the
failure rate of each option value, and the locations seldom or never reachable across the
seeds where they were shuffled (a rule too strict, or a location the logic cannot see).
``--json`` also writes the failures and statistics as JSON. Nothing is written to the game.

    python tools/stress_seeds.py GAME.nup --count 200 --report stress.txt
    python tools/stress_seeds.py GAME.nup --count 50 --preset everything --change 0.5 --seed nightly
    python tools/stress_seeds.py GAME.nup --count 20 --only stress-15 --timeout 1800   # one seed again

Seeds run in ``--jobs`` worker processes (each reads the game once). A seed still planning after
``--timeout`` seconds is stopped and reported as a ``timeout`` failure (its worker restarts).

Limits: the seeds are checked against our own logic. A rule that is wrong for the remake (a
check that really needs the Hookshot) only shows in ``python -m oot_rando audit`` or in game.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import queue
import random
import sys
import time
import traceback
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

PRESETS = ('ap_defaults', 'everything', 'prudent')
# Options left as the preset has them: inventory and lists, and cosmetic or app-only choices.
KEPT = {'start_inventory_from_pool'}
DRAWS = 50          # attempts at a combination validate accepts


def drawable(option):
    from oot_rando.logic import rando_options
    if option.kind in ('items', 'list') or option.name in KEPT:
        return ()
    values = []
    for value in option.allowed():
        if value == 'random' or value in option.named or option.supported(value):
            values.append(value)
    return tuple(values) if len(values) > 1 and option.name in rando_options.BY_NAME else ()


def draw_settings(rng, preset_name, change):
    """(options, changed): a preset with random changes that ``validate`` accepts."""
    from oot_rando.logic import rando_options
    for _ in range(DRAWS):
        options = rando_options.preset(preset_name)
        changed = {}
        for option in rando_options.OPTIONS:
            values = drawable(option)
            if values and rng.random() < change:
                value = rng.choice(values)
                if value != options.get(option.name):
                    options[option.name] = changed[option.name] = value
        try:
            return rando_options.validate(options, supported_only=True), changed
        except ValueError:
            continue
    return rando_options.validate(rando_options.preset(preset_name)), {}


def check_seed(world, options, seed_key):
    """(failure or None, result). ``failure``: (kind, message)."""
    from oot_rando.randomizer import full_randomizer
    data, groups, enemies, extra = world
    try:
        result = full_randomizer.plan(data, options, groups, enemies, seed_key, True, extra=extra)
    except full_randomizer.FillError as error:
        # Settings the fill refuses before trying (more progression than locations in logic).
        kind = 'refused' if 'reduce the options' in str(error) else 'fill'
        return (kind, str(error)), None
    items = {p['id']: p['item'] for p in result['placements']}
    replay = full_randomizer.replay(data, options, groups, enemies, items, extra=extra, seed_key=seed_key)
    if not replay['beatable']:
        reasons = []
        if replay['before_adult_missing']:
            reasons.append('Door of Time items missing before adulthood: ' + ', '.join(replay['before_adult_missing']))
        if replay['unreachable_souls']:
            reasons.append('souls out of reach: ' + ', '.join(replay['unreachable_souls']))
        return ('not beatable', '; '.join(reasons) or 'victory out of reach on replay'), result
    if options.get('accessibility') == 'full' and replay['unreachable']:
        names = [str(result['matches'][g]['ap'][:1]) for g in replay['unreachable'][:5]]
        return ('unreachable', f"{len(replay['unreachable'])} locations out of reach: " + ', '.join(names)), result
    return None, result


def load_world(nup_path):
    from oot_rando.formats.inspect_nup import Nup
    from oot_rando.formats.inspect_resources import dictionaries
    from oot_rando.game.extra_sources import scan_world
    from oot_rando.game.world_maps import effective_members
    from oot_rando.logic.world import World
    nup = Nup(nup_path)
    try:
        _, groups, enemies, extra = scan_world(nup, dictionaries(nup), effective_members(nup))
    finally:
        nup.stream.close()
    return World(), groups, enemies, extra


def summary(result):
    """What the main process keeps of a plan: each spoiler location and its sphere."""
    if result is None:
        return None
    kinds = {p['id']: p['kind'] for p in result['placements']}
    # Only locations the logic sees: a 'junk' location (no reliable AP match, remake-only
    # area) is shuffled for its filler but never has a sphere.
    return [(entry['location'], entry['sphere']) for entry in result['spoiler']
            if kinds.get(entry['id']) != 'junk']


def worker(nup_path, tasks, results):
    sys.path.insert(0, str(ROOT / 'src'))
    world = load_world(nup_path)
    results.put(('ready', os.getpid(), None))
    while True:
        task = tasks.get()
        if task is None:
            return
        index, options, seed_key = task
        results.put(('start', os.getpid(), index))
        try:
            failure, result = check_seed(world, options, seed_key)
        except Exception:        # noqa: BLE001 - a crash is a finding too
            failure, result = ('crash', traceback.format_exc(limit=6).strip().splitlines()[-1]), None
        results.put(('done', os.getpid(), (index, failure, summary(result))))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('nup')
    parser.add_argument('--count', type=int, default=100, help='seeds to plan (default 100)')
    parser.add_argument('--seed', default='stress', help='base of the seed names (same base = same seeds)')
    parser.add_argument('--preset', choices=PRESETS, help='always this preset (default: drawn per seed)')
    parser.add_argument('--change', type=float, default=0.3, help='chance to change each option (default 0.3)')
    parser.add_argument('--jobs', type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)),
                        help='worker processes (default: half the CPU threads, at most 4)')
    parser.add_argument('--timeout', type=float, default=180.0, help='seconds before a seed is stopped (default 180)')
    parser.add_argument('--only', nargs='+', metavar='SEED', help='run only these seeds of the run (e.g. stress-15)')
    parser.add_argument('--report', default='stress_seeds.txt')
    parser.add_argument('--json', help='also write failures and statistics to this JSON file')
    args = parser.parse_args(argv)

    started = time.time()
    rng = random.Random(hashlib.sha256(args.seed.encode()).digest())
    seeds = []
    for index in range(args.count):
        preset_name = args.preset or rng.choice(PRESETS)
        options, changed = draw_settings(rng, preset_name, args.change)
        seeds.append((preset_name, options, changed, f'{args.seed}-{index}'))
    if args.only:
        seeds = [seed for seed in seeds if seed[3] in set(args.only)]
        args.count = len(seeds)
        if not seeds:
            parser.error('none of --only is a seed of this run')

    context = multiprocessing.get_context('spawn')
    tasks, results = context.Queue(), context.Queue()
    workers = {}

    def spawn():
        process = context.Process(target=worker, args=(args.nup, tasks, results), daemon=True)
        process.start()
        workers[process.pid] = {'process': process, 'index': None, 'since': None}

    print(f'Reading the game in {args.jobs} worker(s)…', flush=True)
    for _ in range(min(args.jobs, args.count)):
        spawn()
    for index, (_, options, _, seed_key) in enumerate(seeds):
        tasks.put((index, options, seed_key))

    outcome, durations, finished = {}, {}, 0
    while finished < args.count:
        try:
            kind, pid, payload = results.get(timeout=1.0)
        except queue.Empty:
            kind = None
        if kind == 'ready':
            print(f'worker {pid} ready', flush=True)
        elif kind == 'start' and pid in workers:
            workers[pid]['index'], workers[pid]['since'] = payload, time.time()
        elif kind == 'done' and pid in workers:
            index, failure, spheres = payload
            durations[index] = time.time() - workers[pid]['since']
            workers[pid]['index'] = None
            outcome[index] = (failure, spheres)
            finished += 1
            preset_name, _, changed, seed_key = seeds[index]
            state = f'{failure[0]}: {failure[1][:90]}' if failure else 'ok'
            print(f'[{finished}/{args.count}] {seed_key} ({preset_name}, {len(changed)} changes) '
                  f'{durations[index]:.1f}s {state}', flush=True)
        for pid, slot in list(workers.items()):
            late = slot['index'] is not None and time.time() - slot['since'] > args.timeout
            if late or not slot['process'].is_alive():
                index = slot['index']
                slot['process'].terminate()
                del workers[pid]
                if index is not None:
                    outcome[index] = (('timeout' if late else 'crash',
                                       f'still planning after {args.timeout:.0f}s' if late else 'worker died'), None)
                    durations[index] = time.time() - slot['since']
                    finished += 1
                    print(f'[{finished}/{args.count}] {seeds[index][3]} {outcome[index][0][0]}', flush=True)
                if finished < args.count:
                    spawn()
    for _ in workers:
        tasks.put(None)

    failures, kinds = [], Counter()
    value_seen, value_failed = Counter(), Counter()
    shuffled_in, unreachable_in, spheres = Counter(), Counter(), defaultdict(list)
    for index, (preset_name, _, changed, seed_key) in enumerate(seeds):
        failure, located = outcome[index]
        for name, value in changed.items():
            value_seen[(name, repr(value))] += 1
            if failure:
                value_failed[(name, repr(value))] += 1
        if failure:
            kinds[failure[0]] += 1
            failures.append({'seed': seed_key, 'preset': preset_name, 'changed': changed,
                             'kind': failure[0], 'message': failure[1]})
        for name, sphere in located or ():
            shuffled_in[name] += 1
            if sphere is None:
                unreachable_in[name] += 1
            else:
                spheres[name].append(sphere)
    times = sorted(durations.values()) or [0.0]
    ok = args.count - len(failures)
    lines = [f'# stress_seeds: {args.count} seeds (base "{args.seed}", change {args.change}), '
             f'{ok} ok, {len(failures)} failed, {time.time() - started:.0f}s '
             f'(median {times[len(times) // 2]:.1f}s a seed, {args.jobs} jobs)',
             '# failures by kind: ' + (', '.join(f'{k} {n}' for k, n in kinds.most_common()) or 'none'), '']
    if failures:
        lines.append('# Failures (reproduce: the preset, then the changed options, same seed name)')
        for f in failures:
            lines.append(f"  {f['seed']} [{f['preset']}] {f['kind']}: {f['message']}")
            lines.append(f"    changed: {json.dumps(f['changed'], sort_keys=True, default=str)}")
        lines.append('')
        lines.append('# Option values most often in failed seeds (failed / drawn, at least 3 draws)')
        rated = sorted(((value_failed[k] / n, value_failed[k], n, k) for k, n in value_seen.items()
                        if n >= 3 and value_failed[k]), reverse=True)
        for rate, bad, n, (name, value) in rated[:40]:
            lines.append(f'  {rate:5.0%}  {bad}/{n}  {name} = {value}')
        lines.append('')
    lines.append('# Logic locations out of reach in at least half the seeds that shuffled them (5+ seeds)')
    lines.append('#   (locations outside the logic are not counted; with "all locations reachable" off a')
    lines.append('#    location may hold junk out of reach; NEVER reachable usually means a rule too strict)')
    never = []
    for name, total in sorted(shuffled_in.items()):
        if total >= 5 and unreachable_in[name] * 2 >= total:
            lines.append(f'  {unreachable_in[name]}/{total}  {name}')
            if unreachable_in[name] == total:
                never.append(name)
    lines.append(f'# never reachable: {len(never)}')
    lines.append('')
    lines.append('# Deepest locations (average sphere, 5+ seeds)')
    deep = sorted(((sum(s) / len(s), name, len(s)) for name, s in spheres.items() if len(s) >= 5), reverse=True)
    for average, name, n in deep[:25]:
        lines.append(f'  {average:5.1f}  {name}  ({n} seeds)')
    Path(args.report).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    if args.json:
        Path(args.json).write_text(json.dumps({
            'failures': failures,
            'locations': {name: {'shuffled': shuffled_in[name], 'unreachable': unreachable_in[name],
                                 'spheres': spheres.get(name, [])} for name in shuffled_in}},
            indent=1, default=str), encoding='utf-8')
    print(f'report in {Path(args.report).resolve()} ({ok}/{args.count} ok)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
