"""Developer tool: find which game files name a GameData entry (read-only).

gamedata_survey only learns names from the event flows and the map layouts. Flags the game
reads from elsewhere (UI layouts, AI/sequence files, the game code) stay unnamed there. This
reads every file of your game package (and the files inside SARC archives), pulls out each
readable word, and reports the words whose murmur3 hash is a GameData entry: name, data type,
default, and the files that mention it. Names and numbers only.

    python tools/string_survey.py GAME.nup --report string_survey.txt
    python tools/string_survey.py GAME.nup --prefix UI/ Logic/ --grep "Menu|Tab|Pouch"

``--grep`` also lists every word (GameData or not) matching the pattern, with its files.
"""
import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from oot_rando.catalog.hashing import murmur3  # noqa: E402
from oot_rando.formats import byml_codec  # noqa: E402
from oot_rando.formats.inspect_nup import Nup  # noqa: E402
from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc  # noqa: E402

GAMEDATA = 'GameData/GameDataList.Product.110.byml.zs'
SKIP_EXT = ('.bntx.zs', '.bntx', '.bfres.zs', '.bfres', '.bwav', '.bars.zs', '.bars', '.bfstm',
            '.webm', '.mp4', '.bfsha.zs', '.bfsha', '.bphsh.zs', '.bphsc.zs', '.bphcl.zs')
WORD = re.compile(rb'[A-Za-z][A-Za-z0-9_.\-]{4,120}')
UTF16_WORD = re.compile(rb'(?:[A-Za-z]\x00)(?:[A-Za-z0-9_.\-]\x00){4,120}')


def members(nup):
    latest = {}
    for full in sorted(nup.entries):
        prefix, _, rest = full.partition('/')
        if rest.startswith(('romfs/', 'exefs/')):
            key = rest
            if key not in latest or prefix == '1':
                latest[key] = full
    return latest


def words(data):
    found = {m.group().decode('ascii') for m in WORD.finditer(data)}
    found |= {m.group().decode('utf-16-le') for m in UTF16_WORD.finditer(data)}
    return found


def unpack(name, data, dicts, depth=0):
    """(name, bytes) of a file and of each file inside it (zstd, SARC), one level deep each."""
    if name.endswith('.zs'):
        try:
            data = decompress(data, dicts)
        except Exception:
            pass
    yield name, data
    if depth < 2 and data[:4] == b'SARC':
        try:
            inner = sarc(data)
        except Exception:
            return
        for sub, raw in inner.items():
            yield from unpack(f'{name}>{sub}', raw, dicts, depth + 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('nup')
    parser.add_argument('--prefix', nargs='+', default=[], metavar='PATH',
                        help='only files under these romfs folders (e.g. UI/ Logic/); default: all')
    parser.add_argument('--grep', default='', help='also list every word matching this pattern')
    parser.add_argument('--report', default='string_survey.txt')
    args = parser.parse_args(argv)
    pattern = re.compile(args.grep, re.I) if args.grep else None

    nup = Nup(args.nup)
    hits = defaultdict(set)      # GameData name -> files
    grepped = defaultdict(set)   # word -> files
    scanned = 0
    try:
        files, dicts = members(nup), dictionaries(nup)
        data = byml_codec.load(decompress(nup.read(files['romfs/' + GAMEDATA]), dicts))['root']['Data']
        entries = {}
        for typ, items in data.items():
            for entry in items:
                entries[int(entry['Hash'])] = (typ, entry)
        for path in sorted(files):
            short = path[6:]
            if path.startswith('romfs/'):
                if args.prefix and not short.startswith(tuple(args.prefix)):
                    continue
                if short.endswith(SKIP_EXT) or short == GAMEDATA or short.startswith('Banc/'):
                    continue
            try:
                raw = nup.read(files[path])
            except Exception:
                continue
            for name, blob in unpack(short, raw, dicts):
                scanned += 1
                for word in words(blob):
                    if murmur3(word) in entries:
                        hits[word].add(name)
                    if pattern and pattern.search(word):
                        grepped[word].add(name)
    finally:
        nup.stream.close()

    def where(found):
        listed = sorted(found)
        return ', '.join(listed[:4]) + (f' (+{len(listed) - 4} more)' if len(listed) > 4 else '')

    lines = [f'# {scanned} files read (map layouts, textures, models and sounds skipped); '
             f'{len(hits)} GameData names found',
             '# GameData names, by first file']
    for word in sorted(hits, key=lambda w: (sorted(hits[w])[0], w)):
        typ, entry = entries[murmur3(word)]
        default = entry.get('DefaultValue', '')
        lines.append(f'  {typ:14} {word}  default={default!r}  in {where(hits[word])}')
    if pattern:
        lines += ['', f'# words matching {args.grep!r}']
        for word in sorted(grepped):
            lines.append(f'  {word}  in {where(grepped[word])}')
    Path(args.report).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'report in {Path(args.report).resolve()} ({len(lines)} lines)')


if __name__ == '__main__':
    main()
