"""Developer tool: list the actors of one map layout near a point (read-only; nothing is written).

Reads your own game package and prints, for every actor of ``Banc/<Area>/<Map>_Static`` (and
``_Dynamic``) within ``--radius`` of ``--at``: its index, Gyaml, Hash, position, ``Presence``
(the flag that makes it appear or not) and the names of its ``Dynamic`` parameters. Use it to
tell apart two actors that stand on the same spot (a child copy and an adult copy, a copy that
only appears after a flag...). Prints names and numbers only: no game art.

    python tools/actor_survey.py GAME.nup SpiritTemple/SpiritTemple --at 0,100,-3 --radius 16
    python tools/actor_survey.py GAME.nup ALL --match Talon      # every map, by actor name
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from oot_rando.formats.inspect_nup import Nup  # noqa: E402
from oot_rando.formats.inspect_resources import Byml, decompress, dictionaries  # noqa: E402


def effective_members(nup):
    result = {}
    for package in ('0', '1'):
        prefix = package + '/romfs/'
        for member in sorted(nup.entries):
            if member.startswith(prefix):
                result[member[len(prefix):]] = member
    return result


def plain(value):
    """A BYML value as JSON-friendly data."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('nup')
    parser.add_argument('layout', help='Area/Map, e.g. SpiritTemple/SpiritTemple')
    parser.add_argument('--at', default='0,0,0', help='x,y,z')
    parser.add_argument('--radius', type=float, default=16.0)
    parser.add_argument('--match', nargs='+', metavar='WORD',
                        help='only actors whose Gyaml contains one of these words (any distance)')
    parser.add_argument('--report', default='actor_survey.txt')
    args = parser.parse_args()
    at = [float(v) for v in args.at.split(',')]
    nup = Nup(args.nup)
    lines = []
    try:
        members = effective_members(nup)
        dicts = dictionaries(nup)
        if args.layout.upper() == 'ALL':      # every map, with --match
            if not args.match:
                parser.error('ALL needs --match')
            layouts = sorted({m[len('Banc/'):-len('_Static.bcett.byml.zs')] for m in members
                              if m.startswith('Banc/') and m.endswith('_Static.bcett.byml.zs')})
        else:
            layouts = [args.layout]
        for layout, kind in ((lay, k) for lay in layouts for k in ('Static', 'Dynamic')):
            path = f'Banc/{layout}_{kind}.bcett.byml.zs'
            if path not in members:
                if len(layouts) > 1:
                    continue
                lines.append(f'== {path}: not in the game')
                word = args.layout.split('/')[-1].lower()
                near = sorted(m for m in members if m.startswith('Banc/') and word in m.lower()
                              and m.endswith('.bcett.byml.zs'))
                for m in near[:40]:
                    lines.append('   did you mean: ' + m)
                continue
            root = Byml(decompress(nup.read(members[path]), dicts)).root
            header = len(lines)
            lines.append(f'== {path}')
            for index, actor in enumerate(root.get('Actors', [])):
                position = actor.get('Translate')
                if not (isinstance(position, list) and len(position) == 3):
                    continue
                if args.match:
                    if not any(w.lower() in str(actor.get('Gyaml', '')).lower() for w in args.match):
                        continue
                elif sum((position[i] - at[i]) ** 2 for i in range(3)) ** 0.5 > args.radius:
                    continue
                dynamic = actor.get('Dynamic') if isinstance(actor.get('Dynamic'), dict) else {}
                others = sorted(k for k in actor if k not in ('Gyaml', 'Hash', 'Translate', 'Dynamic',
                                                              'Presence', 'Rotate', 'Scale', 'SRTHash'))
                lines.append(f"[{index}] {actor.get('Gyaml')}  hash {actor.get('Hash')}  "
                             f"at {', '.join(f'{v:.2f}' for v in position)}")
                if actor.get('Name'):
                    lines.append(f"      Name: {actor['Name']}")
                if actor.get('Presence'):
                    lines.append('      Presence: ' + json.dumps(plain(actor['Presence'])))
                if dynamic:
                    lines.append('      Dynamic: ' + json.dumps(plain(dynamic))[:400])
                if others:
                    lines.append('      Other fields: ' + ', '.join(map(str, others)))
                for key in ('Phive', 'Links', 'ExternalParameter'):
                    if key in actor:
                        lines.append(f'      {key}: ' + json.dumps(plain(actor[key]))[:300])
            if len(layouts) > 1 and len(lines) == header + 1:
                lines.pop()                   # no match in this map
    finally:
        nup.stream.close()
    text = '\n'.join(lines)
    Path(args.report).write_text(text + '\n', encoding='utf-8')
    print(text)
    print(f'\nSaved to {args.report}')


if __name__ == '__main__':
    main()
