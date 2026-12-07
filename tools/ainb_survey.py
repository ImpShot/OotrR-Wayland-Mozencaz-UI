"""Developer tool: list the node kinds of the game's AI/logic graphs (AINB), read-only.

Writes, for every loose ``.ainb`` file of your own game (and the members of the AI packs
with ``--packs``), the names of its nodes that contain one of the words, and how many
files use each matching node name. ``--file`` dumps every node of one file (name, inputs).
Names and numbers only.

    python tools/ainb_survey.py GAME.nup --find BoolExp GameData --report ainb_survey.txt
    python tools/ainb_survey.py GAME.nup --file Sequence/MainUpdate.module.ainb --report ainb_survey.txt
    python tools/ainb_survey.py GAME.nup --file Sequence/MainUpdate.module.ainb --json ainb_json

``--json DIR`` also writes each ``--file`` graph whole (``ainb`` package dictionary) as JSON.
"""
import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from oot_rando.formats.inspect_nup import Nup  # noqa: E402
from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc  # noqa: E402


def members(nup):
    latest = {}
    for full in sorted(nup.entries):
        prefix, _, rest = full.partition('/')
        if rest.startswith('romfs/') and (rest[6:] not in latest or prefix == '1'):
            latest[rest[6:]] = full
    return latest


def raw_of(nup, files, dicts, path):
    data = nup.read(files[path])
    return decompress(data, dicts) if path.endswith('.zs') else data


def main(argv=None):
    import ainb
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('nup')
    parser.add_argument('--find', nargs='+', default=[], metavar='WORD')
    parser.add_argument('--file', nargs='+', default=[], metavar='PATH', help='dump every node of these files')
    parser.add_argument('--packs', action='store_true', help='also search the AINB members of Pack/AI.*.pack.zs')
    parser.add_argument('--json', metavar='DIR', help='also write each --file graph whole, as JSON, in this folder')
    parser.add_argument('--report', default='ainb_survey.txt')
    args = parser.parse_args(argv)
    lines, users, hits = [], Counter(), defaultdict(set)
    words = [w.lower() for w in args.find]
    nup = Nup(args.nup)
    try:
        files, dicts = members(nup), dictionaries(nup)
        sources = []
        for path in sorted(files):
            if path.endswith(('.ainb', '.ainb.zs')):
                sources.append((path, lambda path=path: raw_of(nup, files, dicts, path)))
        if args.packs:
            for path in sorted(p for p in files if p.startswith('Pack/AI.') and p.endswith('.pack.zs')):
                try:
                    content = sarc(raw_of(nup, files, dicts, path))
                except Exception:
                    continue
                for member, raw in sorted(content.items()):
                    if member.endswith('.ainb'):
                        sources.append((f'{path}:{member}', lambda raw=raw: raw))
        dumps = set(args.file)
        for name, read in sources:
            if not words and name not in dumps:
                continue
            try:
                nodes = ainb.AINB.from_binary(read()).as_dict()['Nodes']
            except Exception:
                continue
            if name in dumps and args.json:
                import json
                out = Path(args.json)
                out.mkdir(parents=True, exist_ok=True)
                target = out / (name.replace('/', '__').replace(':', '__') + '.json')
                target.write_text(json.dumps(ainb.AINB.from_binary(read()).as_dict(), indent=1, default=str),
                                  encoding='utf-8')
            if name in dumps:
                lines.append(f'== {name}: {len(nodes)} nodes')
                for node in nodes:
                    inputs = node.get('Parameters', {}).get('Inputs', {})
                    shown = {kind: [(p.get('Name'), p.get('Default Value')) for p in values]
                             for kind, values in inputs.items()}
                    lines.append(f"  [{node['Node Index']}] {node['Name']} {node['Node Type']} {shown}"[:400])
                lines.append('')
            for node in nodes:
                if words and any(w in node['Name'].lower() for w in words):
                    users[node['Name']] += 1
                    if len(hits[node['Name']]) < 5:
                        hits[node['Name']].add(name)
    finally:
        nup.stream.close()
    if words:
        lines.append(f'# node names with {" ".join(args.find)}: name, uses, a few files')
        for node_name, count in users.most_common():
            lines.append(f'  {node_name}  x{count}  ' + ', '.join(sorted(hits[node_name])))
    Path(args.report).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'report in {Path(args.report).resolve()} ({len(lines)} lines)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
