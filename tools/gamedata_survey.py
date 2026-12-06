"""Developer tool: survey the game's GameData list (read-only), to plan new conditions.

Reads your own game package and writes a text report:

* every data type (Bool, Int, BoolExp...) and how many entries it has;
* for each expression type (``*Exp``): how often each operation code is used, and a few
  whole programs for every code other than the known ones (push Bool 0, AND 3, OR 4,
  NOT 5, push BoolExp 10), with the names of the entries they read when known;
* with ``--find``: every entry whose name contains one of the words, with its type and
  default value.

Names are not stored in GameData (only their murmur3 hash): they are found by hashing every
text of the event flows (and the map layouts with ``--maps``). Names and numbers only.

    python tools/gamedata_survey.py GAME.nup --find Heart Life Token BossKey --report gamedata_survey.txt
    python tools/gamedata_survey.py GAME.nup --type Int --report ints_survey.txt
"""
import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from oot_rando.catalog.hashing import murmur3  # noqa: E402
from oot_rando.formats import byml_codec  # noqa: E402
from oot_rando.formats.evfl_tools import parse_flow  # noqa: E402
from oot_rando.formats.inspect_nup import Nup  # noqa: E402
from oot_rando.formats.inspect_resources import decompress, dictionaries  # noqa: E402

GAMEDATA = 'GameData/GameDataList.Product.110.byml.zs'
KNOWN_OPS = {0, 3, 4, 5, 10}
EXAMPLES = 6


def members(nup):
    latest = {}
    for full in sorted(nup.entries):
        prefix, _, rest = full.partition('/')
        if rest.startswith('romfs/') and (rest[6:] not in latest or prefix == '1'):
            latest[rest[6:]] = full
    return latest


def strings(value, found):
    """Every text inside ``value`` (dicts, lists, evfl containers), added to ``found``."""
    if isinstance(value, str):
        found.add(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            strings(key, found)
            strings(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            strings(item, found)
    elif hasattr(value, 'data') and isinstance(getattr(value, 'data'), dict):
        strings(value.data, found)


def flow_names(nup, files, dicts):
    found = set()
    for path in sorted(p for p in files if p.startswith('Event/EventFlow/') and p.endswith('.bfevfl.zs')):
        try:
            flow = parse_flow(decompress(nup.read(files[path]), dicts))
        except Exception:
            continue
        for event in (flow.flowchart.events if flow.flowchart is not None else ()):
            params = getattr(event.data, 'params', None)
            if params is not None:
                strings(params.data, found)
    return found


def map_names(nup, files, dicts):
    found = set()
    for path in sorted(p for p in files if p.startswith('Banc/') and p.endswith('.bcett.byml.zs')):
        try:
            strings(byml_codec.load(decompress(nup.read(files[path]), dicts))['root'], found)
        except Exception:
            continue
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('nup')
    parser.add_argument('--find', nargs='+', metavar='WORD', default=[], help='list entries whose name has a word')
    parser.add_argument('--maps', action='store_true', help='also take names from the map layouts (slower)')
    parser.add_argument('--type', nargs='+', default=[], metavar='TYPE',
                        help='list every entry of these data types (e.g. Int), named or not')
    parser.add_argument('--reads', nargs='+', default=[], metavar='NAME',
                        help='list every expression whose program reads one of these entries (exact names)')
    parser.add_argument('--report', default='gamedata_survey.txt')
    args = parser.parse_args(argv)
    nup = Nup(args.nup)
    try:
        files, dicts = members(nup), dictionaries(nup)
        data = byml_codec.load(decompress(nup.read(files[GAMEDATA]), dicts))['root']['Data']
        texts = flow_names(nup, files, dicts)
        if args.maps:
            texts |= map_names(nup, files, dicts)
    finally:
        nup.stream.close()
    # Derived names: IsGet.<actor>, PouchData.<actor>.StockNum, DungeonInfo.<folder>.<field>...
    extra = set()
    for text in texts:
        if text.startswith(('Item_', 'Obj_', 'Weapon_', 'Armor_')):
            extra.update({'IsGet.' + text, f'PouchData.{text}.StockNum'})
    texts |= extra
    names = {murmur3(t): t for t in texts}

    def name(value):
        return names.get(int(value), f'#{int(value)}')

    lines = ['# Data types']
    for typ, entries in sorted(data.items()):
        lines.append(f'  {typ:24} {len(entries)} entries')
    lines.append('')
    for typ, entries in sorted(data.items()):
        if not typ.endswith('Exp'):
            continue
        ops, examples = Counter(), defaultdict(list)
        for entry in entries:
            program = [[int(v) for v in step] for step in entry.get('Values', [])]
            for step in program:
                if step:
                    ops[step[0]] += 1
            for op in {step[0] for step in program if step} - KNOWN_OPS:
                if len(examples[op]) < EXAMPLES:
                    examples[op].append((entry, program))
        lines.append(f'# {typ}: operation codes ' + ', '.join(f'{op}x{n}' for op, n in sorted(ops.items())))
        for op, found in sorted(examples.items()):
            lines.append(f'  code {op}:')
            for entry, program in found:
                shown = []
                for step in program:
                    if len(step) >= 2 and step[0] in (0, 1, 2, 6, 7, 8, 9, 10, 11, 12):
                        shown.append([step[0], name(step[1]), *step[2:]])
                    else:
                        shown.append(step)
                lines.append(f'    {name(entry["Hash"])}: {shown}')
        lines.append('')
    if args.find:
        words = [w.lower() for w in args.find]
        lines.append(f'# --find {" ".join(args.find)}')
        for typ, entries in sorted(data.items()):
            for entry in entries:
                if 'Hash' not in entry:
                    continue
                text = names.get(int(entry['Hash']))
                if text and any(w in text.lower() for w in words):
                    default = entry.get('DefaultValue', '')
                    lines.append(f'  {typ:16} {text}  default={default!r}  save={entry.get("SaveFileIndex")}')
        lines.append('')
    if args.reads:
        wanted = {murmur3(n): n for n in args.reads}
        lines.append(f'# --reads {" ".join(args.reads)}: expressions reading them, whole programs')
        for typ, entries in sorted(data.items()):
            if not typ.endswith('Exp'):
                continue
            for entry in entries:
                program = [[int(v) for v in step] for step in entry.get('Values', [])]
                hit = sorted({wanted[step[1]] for step in program if len(step) >= 2 and step[1] in wanted})
                if not hit:
                    continue
                shown = []
                for step in program:
                    if len(step) >= 2 and step[0] in (0, 1, 2, 6, 7, 8, 9, 10, 11, 12, 15, 18, 19):
                        shown.append([step[0], name(step[1]), *step[2:]])
                    else:
                        shown.append(step)
                lines.append(f'  {typ:10} {name(entry["Hash"])}  save={entry.get("SaveFileIndex")}  '
                             f'reads {", ".join(hit)}: {shown}')
        lines.append('')
    for typ in args.type:
        lines.append(f'# every {typ} entry (name or #hash, default, save file)')
        for entry in data.get(typ, []):
            if 'Hash' in entry:
                lines.append(f'  {name(entry["Hash"])}  default={entry.get("DefaultValue", "")!r}  '
                             f'save={entry.get("SaveFileIndex")}')
        lines.append('')
    lines.append(f'# {len(names)} names known from the game\'s texts')
    Path(args.report).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'report in {Path(args.report).resolve()} ({len(lines)} lines)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
