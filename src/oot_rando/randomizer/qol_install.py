"""Quality-of-life install without randomization: intro skip and fast chests.

Writes the folder ``OoT_QoL`` into the emulator's title folder from the player's own
game file; nothing of the game is shipped. The patches are those of the randomizer
(``patching.qol_patches``, by Mozencaz, reused with his permission), applied and
compressed by the same code.
"""
import argparse
import json
import shutil
from pathlib import Path
from typing import NamedTuple

from oot_rando.formats.inspect_nup import Nup
from oot_rando.formats.inspect_resources import decompress, dictionaries
from oot_rando.game.tracking_metadata import GAMEDATA
from oot_rando.game.world_maps import effective_members
from oot_rando.patching.item_toasts import seed_toasts_reconciled
from oot_rando.patching.qol_patches import (
    CHEST_FLOW,
    EVENT_SETTINGS,
    INTRO,
    INTRO_PARENT,
    SMALL_CHEST_FLOW,
    patch_intro,
    quick_chest,
    quick_small_chest,
    sha256,
)
from oot_rando.patching.randomize_kokiri import BUILD, TITLE, check_supported_game
from oot_rando.randomizer.randomizer_core import (GENERATOR_VERSION, compress_changed, complete_event_info,
                                                  grow_resource_table, json_document, publish_mod, source_reader)
from oot_rando.randomizer.artifact import QOL_FOLDER, QOL_KIND, is_qol_install, is_randomizer_seed
from oot_rando.randomizer.mods_folder import conflicting_mods, validate_mod_directory

CREDIT = 'Patches from OotrR by Mozencaz, reused with his permission.'
NO_OPTION = 'Choose at least one option: the intro skip, the fast chests, or in-game item toasts.'


class QolInstall(NamedTuple):
    folder: Path
    warnings: list


def generate_qol_files(nup_path, intro_skip=True, fast_chests=True, progress=None, *, in_game_toasts=None):
    """Return (files, manifest): the resources to write under ``romfs/`` and the folder's manifest."""
    use_toasts = bool(fast_chests) if in_game_toasts is None else bool(in_game_toasts)
    if not (intro_skip or fast_chests or use_toasts):
        raise ValueError(NO_OPTION)
    report = progress or (lambda message: None)
    report('Checking the game…')
    nup = Nup(nup_path)
    try:
        check_supported_game(nup)
        d = dictionaries(nup)
        members = effective_members(nup)
        sources, files, skips, extra_raw = {}, {}, {}, {}
        read = source_reader(nup, members, sources)
        if intro_skip:
            report('Skippable introduction…')
            files[INTRO] = patch_intro(read(INTRO), read(INTRO_PARENT))
            skips['intro'] = ['Dm_Kokiri_0000']
        current_flow = lambda path: extra_raw[path] if path in extra_raw else decompress(read(path), d)
        if use_toasts:
            report('Non-blocking HUD item toasts…')
            from oot_rando.patching.item_toasts import (
                FIRST_PICKUP_SUPPRESSED_FLAGS,
                apply_first_pickup_suppression,
                apply_item_toasts,
                apply_toast_mals,
                patch_big_chest_event_setting,
            )
            skips['item_toasts'] = apply_item_toasts(extra_raw, current_flow)
            skips['item_toasts']['mals'] = apply_toast_mals(extra_raw, members, current_flow)
            extra_raw[GAMEDATA] = apply_first_pickup_suppression(current_flow(GAMEDATA))
            skips['item_toasts']['suppressed_first_pickups'] = dict(FIRST_PICKUP_SUPPRESSED_FLAGS)
            extra_raw[EVENT_SETTINGS] = patch_big_chest_event_setting(current_flow(EVENT_SETTINGS))
            skips['item_toasts']['big_chest_event_setting'] = True
            skips.update(complete_event_info(extra_raw, nup, members, d, read))
        elif fast_chests:
            report('Fast chest animations…')
            extra_raw[CHEST_FLOW], skips['quick_chest'] = quick_chest(current_flow(CHEST_FLOW))
            extra_raw[SMALL_CHEST_FLOW], skips['quick_small_chest'] = quick_small_chest(current_flow(SMALL_CHEST_FLOW))
            skips.update(complete_event_info(extra_raw, nup, members, d, read))
        growths = {}
        compress_changed(extra_raw, files, growths, read, d)
        allocations = grow_resource_table(files, growths, {}, read, d)
    finally:
        nup.stream.close()
    options = {'intro_skip': bool(intro_skip), 'fast_chests': bool(fast_chests)}
    if in_game_toasts is not None and use_toasts != bool(fast_chests):
        options['in_game_toasts'] = use_toasts
    manifest = {'schema_version': 1, 'kind': QOL_KIND, 'generator_version': GENERATOR_VERSION,
                'title_id': TITLE, 'build_id': BUILD,
                'options': options,
                'files': {p: {'size': len(v), 'sha256': sha256(v)} for p, v in sorted(files.items())},
                'source_files': dict(sorted(sources.items())), 'resource_allocations': allocations, 'skips': skips,
                'credit': CREDIT}
    return files, manifest


def install_warnings(title_directory, manifest):
    """What may stop the emulator from using ``OoT_QoL``: a seed enabled beside it, or another mod
    changing the same resources."""
    title_directory = Path(title_directory)
    if not title_directory.is_dir():
        return []
    warnings = []
    seeds = [other.name for other in sorted(title_directory.iterdir()) if is_randomizer_seed(other)]
    if seeds:
        warnings.append('A randomizer seed is installed (' + ', '.join(seeds) + '). The randomizer already '
                        'contains its own quality of life, and the emulator turns ' + QOL_FOLDER
                        + ' off while a seed is enabled.')
    shared = conflicting_mods(title_directory, manifest, QOL_FOLDER)
    if shared:
        warnings.append('Other mods change the same resources: ' + ', '.join(shared)
                        + '. Only one of them can apply; disable the others.')
    return warnings


def install_qol(nup_path, title_directory, intro_skip=True, fast_chests=True, progress=None, *, in_game_toasts=None):
    """Write ``OoT_QoL`` into ``title_directory``, replacing an earlier install of it.

    The files are generated before anything on disk changes. A folder of that name that this
    application did not write is never replaced. Returns the folder and the warnings."""
    report = progress or (lambda message: None)
    title_directory = validate_mod_directory(title_directory)
    destination = title_directory / QOL_FOLDER
    if destination.exists() and not is_qol_install(destination):
        raise ValueError('Folder ' + QOL_FOLDER + ' already exists in the mods and is not a quality-of-life '
                         'install of this application. Move it away, then install again.')
    files, manifest = generate_qol_files(
        nup_path, intro_skip, fast_chests, report, in_game_toasts=in_game_toasts
    )
    warnings = install_warnings(title_directory, manifest)
    for warning in warnings:
        report('Warning: ' + warning)
    report('Writing the mod…')
    if destination.exists():
        shutil.rmtree(destination)
    from oot_rando.longshot_v4 import format_mod_toml, profile_dir_for_mods, register_single_mod_in_profile
    qol_toml = format_mod_toml(
        mod_id='local/oot_qol',
        name='OoT Quality of Life',
        version='1.0.0',
        order='last',
        description='Standalone intro skip and fast chest patches for Ocarina of Time Remake.',
    ).encode('utf-8')
    publish_mod(destination, files, {'manifest.json': json_document(manifest), 'mod.toml': qol_toml})
    try:
        if profile_dir_for_mods(title_directory) is not None:
            register_single_mod_in_profile(
                title_directory,
                QOL_FOLDER,
                mod_id='local/oot_qol',
                name='OoT Quality of Life',
                order='last',
                enabled=True,
                nup_path=str(nup_path),
            )
    except Exception:
        pass
    report('Installed: ' + str(destination))
    return QolInstall(destination, warnings)


def reconcile_seed_toasts(seed_dir: str | Path, nup_path: str | Path, enabled: bool = True, progress=None) -> dict:
    """Ensure a staged/installed seed or ``OoT_QoL`` folder matches ``enabled`` (``in_game_toasts``).

    * No-op (``changed=False``) when ``seed_dir`` already matches ``enabled`` at the v4.0.0 schema.
    * Preserves ``seed_id``, ``save_seed_id``, ``saves_from``, placements, ``mod.toml`` id, and any
      auxiliary metadata files in ``seed_dir`` when toggling ``On <-> Off`` or upgrading an older seed.
    """
    import os
    import tempfile
    from oot_rando import __version__ as app_version
    from oot_rando.longshot_v4 import format_mod_toml
    from oot_rando.randomizer.randomizer_core import Settings, generate, settings_identity
    from oot_rando.versions import is_newer

    target_dir = Path(seed_dir).resolve()
    manifest_path = target_dir / 'manifest.json'
    if not manifest_path.is_file():
        raise ValueError(f'Missing manifest.json in {target_dir}')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if not isinstance(manifest, dict):
        raise ValueError(f'Invalid manifest.json in {target_dir}')

    want = bool(enabled)
    if seed_toasts_reconciled(manifest, want):
        return {
            'changed': False,
            'enabled': want,
            'kind': 'qol' if manifest.get('kind') == QOL_KIND else 'seed',
            'seed_dir': str(target_dir),
            'seed_id': manifest.get('seed_id'),
        }

    # Preserve custom mod.toml (e.g. id = "ootr/seed") and extra launcher/test metadata files.
    standard_names = {'manifest.json', 'checks.json', 'spoiler.json', 'tracking.json', 'spoiler.txt', 'mod.toml'}
    preserved_files: dict[str, bytes] = {}
    existing_mod_toml: bytes | None = None
    for child in target_dir.iterdir():
        if not child.is_file():
            continue
        if child.name == 'mod.toml':
            existing_mod_toml = child.read_bytes()
        elif child.name not in standard_names:
            preserved_files[child.name] = child.read_bytes()

    if manifest.get('kind') == QOL_KIND:
        opts = manifest.get('options') if isinstance(manifest.get('options'), dict) else {}
        intro_skip = bool(opts.get('intro_skip', True))
        fast_chests = bool(opts.get('fast_chests', True))
        if not (intro_skip or fast_chests or want):
            new_files: dict[str, bytes] = {}
            new_manifest = dict(manifest)
            new_manifest['options'] = {'intro_skip': False, 'fast_chests': False, 'in_game_toasts': False}
            new_manifest['files'] = {}
            new_manifest['resource_allocations'] = []
            new_manifest['skips'] = {}
        else:
            new_files, new_manifest = generate_qol_files(
                nup_path,
                intro_skip=intro_skip,
                fast_chests=fast_chests,
                progress=progress,
                in_game_toasts=want,
            )
        qol_toml = existing_mod_toml or format_mod_toml(
            mod_id='local/oot_qol',
            name='OoT Quality of Life',
            version='1.0.0',
            order='last',
            description='Standalone intro skip and fast chest patches for Ocarina of Time Remake.',
        ).encode('utf-8')
        parent_dir = target_dir.parent
        stage_parent = Path(tempfile.mkdtemp(prefix=f'.qol-reconcile-{target_dir.name}-', dir=str(parent_dir)))
        backup_dir: Path | None = None
        try:
            stage_out = stage_parent / target_dir.name
            publish_mod(
                stage_out,
                new_files,
                {'manifest.json': json_document(new_manifest), 'mod.toml': qol_toml, **preserved_files},
            )
            backup_dir = stage_parent / '.prev_target'
            os.replace(target_dir, backup_dir)
            try:
                os.replace(stage_out, target_dir)
            except Exception:
                if backup_dir.exists() and not target_dir.exists():
                    os.replace(backup_dir, target_dir)
                raise
        finally:
            shutil.rmtree(stage_parent, ignore_errors=True)
        return {
            'changed': True,
            'enabled': want,
            'kind': 'qol',
            'seed_dir': str(target_dir),
            'seed_id': None,
        }

    if not isinstance(manifest.get('settings'), dict):
        raise ValueError(f'Manifest in {target_dir} has no settings dictionary.')
    raw_settings = dict(manifest['settings'])
    raw_settings['in_game_toasts'] = want
    settings = Settings.from_dict(raw_settings)

    prev_seed_id = str(manifest.get('seed_id') or '')
    new_seed_id = settings_identity(settings)
    save_seed_id = manifest.get('save_seed_id')
    if not save_seed_id and prev_seed_id and prev_seed_id != new_seed_id:
        save_seed_id = prev_seed_id

    origin = manifest.get('saves_from')
    if not origin:
        made_by = manifest.get('app_version')
        if made_by and is_newer(app_version, str(made_by)):
            origin = str(made_by)

    gen_kwargs = {}
    if save_seed_id:
        gen_kwargs['save_seed_id'] = save_seed_id
    if origin:
        gen_kwargs['saves_from'] = origin

    parent_dir = target_dir.parent
    stage_parent = Path(tempfile.mkdtemp(prefix=f'.toast-reconcile-{target_dir.name}-', dir=str(parent_dir)))
    backup_dir = None
    try:
        stage_out = stage_parent / target_dir.name
        new_manifest = generate(nup_path, stage_out, settings, progress=progress, **gen_kwargs)
        if existing_mod_toml is not None:
            (stage_out / 'mod.toml').write_bytes(existing_mod_toml)
        for extra_name, extra_bytes in preserved_files.items():
            (stage_out / extra_name).write_bytes(extra_bytes)
        backup_dir = stage_parent / '.prev_target'
        os.replace(target_dir, backup_dir)
        try:
            os.replace(stage_out, target_dir)
        except Exception:
            if backup_dir.exists() and not target_dir.exists():
                os.replace(backup_dir, target_dir)
            raise
    finally:
        shutil.rmtree(stage_parent, ignore_errors=True)
    return {
        'changed': True,
        'enabled': want,
        'kind': 'seed',
        'seed_dir': str(target_dir),
        'seed_id': new_manifest['seed_id'],
    }


def main(argv):
    """``qol-install GAME.nup MODS_DIR [--intro-skip|--no-intro-skip] [--fast-chests|--no-fast-chests] [--in-game-toasts|--no-in-game-toasts]``."""
    parser = argparse.ArgumentParser(
        prog='qol-install', description="Install the quality-of-life patches only (no randomization) "
                                        "into the emulator's mods folder.")
    parser.add_argument('nup', help='your Ocarina of Time .nup file')
    parser.add_argument('mods_dir', help="the emulator's load/" + TITLE
                        + ' folder (or the mods folder next to hookshot.exe)')
    parser.add_argument('--intro-skip', action=argparse.BooleanOptionalAction, default=True,
                        help='skip the introduction cutscene (default: on)')
    parser.add_argument('--fast-chests', action=argparse.BooleanOptionalAction, default=True,
                        help='open big and small chests without their cutscene (default: on)')
    parser.add_argument('--in-game-toasts', action=argparse.BooleanOptionalAction, default=None,
                        help='enable non-blocking HUD item toasts and heart/magic freeze suppression')
    args = parser.parse_args(argv)
    use_toasts = bool(args.fast_chests) if args.in_game_toasts is None else bool(args.in_game_toasts)
    if not (args.intro_skip or args.fast_chests or use_toasts):
        parser.error(NO_OPTION)
    result = install_qol(
        args.nup, args.mods_dir, args.intro_skip, args.fast_chests, print, in_game_toasts=args.in_game_toasts
    )
    print(json.dumps({'installed': str(result.folder), 'warnings': len(result.warnings)}))
    return 0
