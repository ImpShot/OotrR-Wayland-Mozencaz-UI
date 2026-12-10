"""Build ``oot_remake.apworld`` from the local game.

The apworld holds the pure Python logic of the application (vendored), the
logic world data and a catalog of the remake's locations (identifiers, hashes
and positions of reward sources; no game asset). It is needed only by whoever
runs the Archipelago generation: put it in Archipelago's ``custom_worlds``.
"""
import json
from pathlib import Path
import zipfile

from oot_rando.paths import resource
from oot_rando.formats.inspect_nup import Nup
from oot_rando.formats.inspect_resources import dictionaries
from oot_rando.game.extra_sources import scan_world
from oot_rando.game.world_maps import effective_members
from oot_rando.logic.world import World
from oot_rando.patching.qol_patches import scan_seed_npcs
from oot_rando.patching.randomize_kokiri import BUILD
from oot_rando.patching.randomize_kokiri import check_supported_game

PACKAGE = 'oot_remake'
WORLD_VERSION = '0.1.1'
MINIMUM_AP_VERSION = '0.6.2'
# Modules needed by the preparation and the bridge: pure Python, no zstd/evfl.
VENDORED = ('__init__.py', 'paths.py',
            'logic/__init__.py', 'logic/rules.py', 'logic/world.py', 'logic/rando_options.py',
            'randomizer/__init__.py', 'randomizer/full_randomizer.py',
            'game/__init__.py', 'game/remake_world.py', 'game/combat.py', 'game/item_forms.py', 'game/extra_sources.py',
            'game/randomizer_categories.py', 'game/check_names.py', 'game/label_overrides.json',
            'patching/__init__.py', 'patching/soul_adapter.py', 'patching/npc_soul_adapter.py', 'patching/key_adapter.py', 'patching/ap_item.py',
            'patching/ap_mailbox.py', 'patching/song_adapter.py', 'patching/child_castle_skip.py',
            'archipelago/__init__.py', 'archipelago/bridge.py',
            'formats/__init__.py', 'formats/evfl_tools.py',
            'catalog/__init__.py', 'catalog/ap_items.py', 'catalog/dungeons.py', 'catalog/filler_drops.py',
            'catalog/forging.py',
            'catalog/hashing.py', 'catalog/keys.py', 'catalog/kokiri_chests.py', 'catalog/songs.py',
            'catalog/souls.py', 'catalog/tokens.py', 'catalog/traps.py')
# Becomes ``oot_remake/__init__.py``. Not a ``.py`` here: it imports Archipelago.
TEMPLATE = 'archipelago/ap_world.py.in'
OPTIONS = 'archipelago/Options.py.in'
DOCS = ('archipelago/docs/setup_en.md', 'archipelago/docs/en_OoT Remake.md')


def scan_game(nup_path, progress=None):
    """(game build, groups, enemies, extra, npcs) of a supported NUP, read-only."""
    nup = Nup(nup_path)
    try:
        return _scan(nup, progress)
    finally:
        nup.stream.close()


def _scan(nup, progress):
    check_supported_game(nup)
    dictionaries_ = dictionaries(nup)
    members = effective_members(nup)
    maps, groups, enemies, extra = scan_world(nup, dictionaries_, members, progress)
    npcs = scan_seed_npcs(maps, {'shuffle_npc_souls': 'all'}, {}, lambda path: nup.read(members[path]), dictionaries_)
    return BUILD, groups, enemies, extra, npcs


def vendored_files():
    """(path inside the vendor folder, source file) of the application part."""
    files = [(f'oot_rando/{name}', resource(name)) for name in VENDORED]
    world = resource('logic', 'world')
    for path in sorted(world.rglob('*')):
        if path.is_file():
            files.append(('oot_rando/' + path.relative_to(resource()).as_posix(), path))
    missing = [str(source) for _, source in files if not source.is_file()]
    if missing:
        raise ValueError('Application files missing for the apworld: ' + ', '.join(missing[:3]))
    return files


def doc_files():
    """(filename inside the apworld docs folder, source file) for bundled docs."""
    files = [(Path(name).name, resource(name)) for name in DOCS]
    missing = [str(source) for _, source in files if not source.is_file()]
    if missing:
        raise ValueError('Application files missing for the apworld: ' + ', '.join(missing[:3]))
    return files


def manifest():
    return {'game': 'OoT Remake', 'world_version': WORLD_VERSION, 'minimum_ap_version': MINIMUM_AP_VERSION,
            'authors': ['OoT Randomizer'], 'version': 7, 'compatible_version': 7}


def write_apworld(catalog, output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + '.tmp')
    with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.write(resource(TEMPLATE), f'{PACKAGE}/__init__.py')
        archive.write(resource(OPTIONS), f'{PACKAGE}/Options.py')
        archive.writestr(f'{PACKAGE}/archipelago.json', json.dumps(manifest(), indent=1))
        archive.writestr(f'{PACKAGE}/catalog.json', json.dumps(catalog, ensure_ascii=False, separators=(',', ':')))
        for name, source in vendored_files():
            archive.write(source, f'{PACKAGE}/vendor/{name}')
        for name, source in doc_files():
            archive.write(source, f'{PACKAGE}/docs/{name}')
    temporary.replace(output)
    return output


def build_apworld(nup_path, output, progress=None):
    """Scan the game, build the catalog and write the apworld. Returns its path."""
    from oot_rando.archipelago.bridge import build_catalog
    report = progress or (lambda message: None)
    report('Reading the game…')
    build, groups, enemies, extra, npcs = scan_game(nup_path, report)
    catalog = build_catalog(World(), groups, enemies, extra, build, report, npcs=npcs)
    report(f'{len(catalog["locations"])} locations, {len(catalog["items"])} items.')
    return write_apworld(catalog, output)
