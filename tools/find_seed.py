"""Developer tool: find a seed text whose fill puts a wanted item at a wanted location, to test
one case in game (e.g. a heart at a Great Fairy). Plans seeds only (no mod is built), with the
settings of a seed you already generated, changing the seed text until one matches.

    python tools/find_seed.py GAME.nup build/seeds/<seed folder> --location "Great Fairy Reward" --item "Heart"

Prints each matching seed text with what it puts where. Type that text in the randomizer's Seed
box, keep the same settings, and generate: the seed is the same. ``--set name=value`` changes an
option first (``--set shuffle_great_fairies=true``); then use those settings in the window too.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))


def parse_value(text):
    lowered = text.lower()
    if lowered in ('true', 'false'):
        return lowered == 'true'
    try:
        return int(text)
    except ValueError:
        return text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('nup')
    parser.add_argument('seed', help='a generated seed folder (its manifest.json gives the settings), or the mods folder: its newest seed')
    parser.add_argument('--location', default='Great Fairy Reward', help='regular expression on location names')
    parser.add_argument('--item', default='Heart', help='regular expression on item names')
    parser.add_argument('--set', action='append', default=[], metavar='NAME=VALUE', help='change an option first')
    parser.add_argument('--tries', type=int, default=40)
    parser.add_argument('--prefix', default='test')
    parser.add_argument('--matches', type=int, default=3, help='stop after this many matching seeds')
    args = parser.parse_args(argv)

    from oot_rando.patching import item_replacements
    from oot_rando.randomizer import full_randomizer
    from oot_rando.randomizer.randomizer_core import Settings, settings_identity
    from stress_seeds import load_world

    folder = Path(args.seed)
    if not (folder / 'manifest.json').is_file():      # a mods folder: its newest seed
        seeds = sorted((p for p in folder.glob('*/manifest.json')), key=lambda p: p.stat().st_mtime)
        if not seeds:
            raise SystemExit(f'No seed (manifest.json) in {folder}')
        folder = seeds[-1].parent
        print('Settings of', folder.name)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    base = dict(manifest['settings'])
    if not isinstance(base.get('full'), dict):
        raise SystemExit('That seed was not made with the full randomizer.')
    base['full'] = dict(base['full'])
    for change in args.set:
        name, _, value = change.partition('=')
        base['full'][name.strip()] = parse_value(value.strip())
    location, item = re.compile(args.location, re.I), re.compile(args.item, re.I)
    print('Reading your game once…', flush=True)
    data, groups, enemies, extra = load_world(args.nup)
    found = 0
    for index in range(1, args.tries + 1):
        text = f'{args.prefix}-{index}'
        settings = Settings.from_dict(dict(base, seed=text))
        rules = item_replacements.economy_replacements(settings.economy_preset, settings.custom_rupee_replacements)
        cycle = item_replacements.ReplacementCycle(rules) if rules else None
        start = time.monotonic()
        try:
            plan = full_randomizer.plan(data, settings.full, groups, enemies, settings_identity(settings),
                                        settings.open_forest, extra=extra,
                                        substitute=cycle.next_target if cycle else None)
        except full_randomizer.FillError as error:
            print(f'{text}: fill failed ({error})', flush=True)
            continue
        hits = [(row['location'], row['item']) for row in plan['spoiler']
                if location.search(row['location']) and item.search(str(row['item']))]
        took = time.monotonic() - start
        if hits:
            found += 1
            print(f'{text}: ' + '; '.join(f'{where} = {what}' for where, what in hits) + f'  ({took:.0f}s)', flush=True)
            if found >= args.matches:
                break
        else:
            print(f'{text}: no match ({took:.0f}s)', flush=True)
    if not found:
        print('No match: try more --tries, or check that the location is shuffled (--set ...).')
    elif args.set:
        print('Remember the changed options: ' + ', '.join(args.set))
    return 0


if __name__ == '__main__':
    sys.exit(main())
