"""Developer tool: search the game's message texts (read-only), to find where a text lives.

Reads one ``Mals`` message archive of your own game (English by default) and writes every
message whose file name, label or text contains one of the words: the file, the label and
the text (control codes shown as ``<..>``). Use it to find which label a sign or a character
reads, before changing or adding a line.

    python tools/message_survey.py GAME.nup --find Signboard GanonCastle --report message_survey.txt
    python tools/message_survey.py GAME.nup --files      # just the message files of the archive
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / 'src' / 'oot_rando').is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from oot_rando.formats import msbt  # noqa: E402
from oot_rando.formats.inspect_nup import Nup  # noqa: E402
from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc  # noqa: E402


def members(nup):
    latest = {}
    for full in sorted(nup.entries):
        prefix, _, rest = full.partition('/')
        if rest.startswith('romfs/') and (rest[6:] not in latest or prefix == '1'):
            latest[rest[6:]] = full
    return latest


def readable(raw):
    text = raw.rstrip(b'\0').decode('utf-8', errors='replace')
    return re.sub(r'[\x00-\x08\x0b-\x1f]', lambda m: f'<{ord(m.group()):02x}>', text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('nup')
    parser.add_argument('--find', nargs='+', default=[], metavar='WORD')
    parser.add_argument('--files', action='store_true', help='list the message files only')
    parser.add_argument('--language', default='USen', help='Mals archive code (USen, EUfr...)')
    parser.add_argument('--report', default='message_survey.txt')
    args = parser.parse_args(argv)
    nup = Nup(args.nup)
    try:
        files, dicts = members(nup), dictionaries(nup)
        archives = sorted(m for m in files if m.startswith('Mals/') and '.Product.110.' in m)
        chosen = [m for m in archives if args.language.lower() in m.lower()] or archives[:1]
        lines = ['# archives: ' + ', '.join(archives), '# reading: ' + chosen[0]]
        content = dict(sarc(decompress(nup.read(files[chosen[0]]), dicts)))
    finally:
        nup.stream.close()
    words = [w.lower() for w in args.find]
    for path in sorted(content):
        if not path.endswith('.msbt'):
            continue
        if args.files:
            lines.append('  ' + path)
            continue
        try:
            message = msbt.load(content[path])
        except Exception as error:      # a layout the minimal reader does not support
            lines.append(f'  {path}: unreadable ({error})')
            continue
        for label, index in sorted(message.labels.items()):
            text = readable(message.texts[index])
            if any(w in path.lower() or w in label.lower() or w in text.lower() for w in words):
                lines.append(f'  {path} :: {label} :: {text[:300]}')
    Path(args.report).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'report in {Path(args.report).resolve()} ({len(lines)} lines)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
