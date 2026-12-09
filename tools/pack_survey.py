"""Developer tool: dump the BYML components of one actor pack as text (read-only).

Reads ``Pack/Actor/<Actor>.pack.zs`` from your own game and prints every member whose
path contains one of the ``--member`` words (any case), as JSON. Use it to read an
actor's AI schedule, shop or pouch parameters. Prints names and numbers only.

    python tools/pack_survey.py GAME.nup Npc_Hylia_Talon_Child --member AIScheduleParam
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from oot_rando.formats import byml_codec  # noqa: E402
from oot_rando.formats.inspect_nup import Nup  # noqa: E402
from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc  # noqa: E402


def members(nup):
    latest = {}
    for full in sorted(nup.entries):
        prefix, _, rest = full.partition('/')
        if rest.startswith('romfs/') and (rest[6:] not in latest or prefix == '1'):
            latest[rest[6:]] = full
    return latest


def plain(value):
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('nup')
    parser.add_argument('actor', help='actor name, e.g. Npc_Hylia_Talon_Child')
    parser.add_argument('--member', nargs='+', default=['AIScheduleParam'], metavar='WORD')
    parser.add_argument('--report', default='pack_survey.txt')
    args = parser.parse_args(argv)
    lines = []
    nup = Nup(args.nup)
    try:
        files = members(nup)
        path = f'Pack/Actor/{args.actor}.pack.zs'
        if path not in files:
            near = sorted(m for m in files if m.startswith('Pack/Actor/') and args.actor.lower() in m.lower())
            print('No such pack:', path)
            for m in near[:40]:
                print('   did you mean:', m)
            return 1
        pack = sarc(decompress(nup.read(files[path]), dictionaries(nup)))
        words = [w.lower() for w in args.member]
        lines.append(f'# {path}: {len(pack)} members')
        for name in sorted(pack):
            lines.append('#   ' + name)
        for name in sorted(pack):
            if not any(w in name.lower() for w in words):
                continue
            lines.append('')
            lines.append('== ' + name)
            try:
                lines.append(json.dumps(plain(byml_codec.load(pack[name])['root']), indent=1))
            except Exception as error:      # not a BYML member
                lines.append(f'(not BYML: {error})')
    finally:
        nup.stream.close()
    Path(args.report).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'report in {Path(args.report).resolve()} ({len(lines)} lines)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
