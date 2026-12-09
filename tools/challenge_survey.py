"""Developer tool: find quest ("challenge") data that names some words (read-only).

The remake drives its quests (the castle visit, the Biggoron sword trade…) by challenge steps.
This tool reads your own game package and prints, as JSON, every entry that mentions one of
the ``--find`` words (any case) in:

* the RSDB tables (``RSDB/*.rstbl.byml.zs``, the latest version of each), entry by entry;
* the BYML members of ``Pack/Bootup*.pack.zs`` whose path contains "Challenge" or "Quest",
  whole member when it mentions a word.

Use it to list a quest's steps and what each step starts (events, timers). Names and numbers
only: no game art.

    python tools/challenge_survey.py GAME.nup --find Goto_HyruleCastle EggHatch --report challenge_survey.txt
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from oot_rando.formats import byml_codec  # noqa: E402
from oot_rando.formats.inspect_nup import Nup  # noqa: E402
from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc  # noqa: E402

PACK_WORDS = ('challenge', 'quest')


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


def mentions(value, words):
    """True when a key or a string anywhere in ``value`` contains one of ``words``."""
    if isinstance(value, dict):
        return any(mentions(k, words) or mentions(v, words) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(mentions(v, words) for v in value)
    if isinstance(value, str):
        low = value.lower()
        return any(w in low for w in words)
    return False


def rsdb_latest(files):
    """``RSDB/<Name>.Product.<n>.rstbl.byml.zs``: the highest version of each table."""
    best = {}
    for path in files:
        match = re.fullmatch(r'RSDB/(.+?)\.Product\.(\d+)\.rstbl\.byml\.zs', path)
        if match:
            name, version = match.group(1), int(match.group(2))
            if name not in best or version > best[name][0]:
                best[name] = (version, path)
    return {name: path for name, (_, path) in sorted(best.items())}


def entries(root):
    """The rows of a table: its top list, or the first list found under a top dict."""
    if isinstance(root, list):
        return root
    if isinstance(root, dict):
        for value in root.values():
            if isinstance(value, list):
                return value
        return [root]
    return []


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('nup')
    parser.add_argument('--find', nargs='+', required=True, metavar='WORD')
    parser.add_argument('--report', default='challenge_survey.txt')
    args = parser.parse_args(argv)
    words = [w.lower() for w in args.find]
    lines = [f'# --find {" ".join(args.find)}']
    nup = Nup(args.nup)
    try:
        files = members(nup)
        dicts = dictionaries(nup)
        tables = rsdb_latest(files)
        lines.append(f'# {len(tables)} RSDB tables')
        for name, path in tables.items():
            try:
                root = byml_codec.load(decompress(nup.read(files[path]), dicts))['root']
            except Exception as error:      # not a BYML table
                lines.append(f'# {path}: not read ({error})')
                continue
            found = [row for row in entries(root) if mentions(row, words)]
            if not found:
                continue
            lines.append('')
            lines.append(f'== {path}: {len(found)} of {len(entries(root))} rows')
            for row in found:
                lines.append(json.dumps(plain(row), ensure_ascii=False))
        for pack_path in sorted(p for p in files if p.startswith('Pack/Bootup') and p.endswith('.pack.zs')):
            pack = sarc(decompress(nup.read(files[pack_path]), dicts))
            for name in sorted(pack):
                if not any(w in name.lower() for w in PACK_WORDS):
                    continue
                try:
                    root = byml_codec.load(pack[name])['root']
                except Exception:
                    continue
                if mentions(root, words) or any(w in name.lower() for w in words):
                    lines.append('')
                    lines.append(f'== {pack_path} :: {name}')
                    lines.append(json.dumps(plain(root), ensure_ascii=False, indent=1))
    finally:
        nup.stream.close()
    Path(args.report).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'report in {Path(args.report).resolve()} ({len(lines)} lines)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
