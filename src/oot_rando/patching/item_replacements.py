"""Rupee reward replacements ("Rupee Mania"), complete randomizer only.

Add economy presets to ``ECONOMY_PRESETS``, with a label, tooltip description
and replacement rules. A target is one item name or an ordered tuple of names,
cycled as matching rewards are replaced.

Rules apply in two places, and each reward is replaced at most once:

* shuffled rewards, inside the planner (``full_randomizer.plan``): the logic
  check, the actors, the spoiler and the tracker all see the replaced item;
* rewards the seed leaves vanilla (``apply_to_generation``): maps, event flows
  and drop tables. A value the randomizer wrote is never replaced again. Each map
  and event edit is recorded in the manifest for ``verify``.

Targets are limited to filler (``CUSTOM_RUPEE_TARGETS``) and the rules must keep
a source of rupees (``keeps_rupee_income``): the logic assumes shops can be paid.
Replacement ammo pickups of the second pass use the quantity in the item name.

One green rupee left vanilla by the seed stays a green rupee (``greg_exception``).
"""
from fnmatch import fnmatchcase
import struct
from random import Random
from typing import NamedTuple

from oot_rando.formats.byml_writer import patch_strings
from oot_rando.formats import byml_codec
from oot_rando.formats.evfl_tools import params_by_event, parse_flow
from oot_rando.formats.inspect_resources import Byml, decompress, sarc
from oot_rando.game.item_forms import (DROP_PREFIX, NATIVE_WORLD, SHOP_PREFIX, WATER_DROP_PREFIX, WATER_PREFIX,
                                      WORLD_CANONICAL, WORLD_PREFIX, canonical_of, form_actor, is_derived,
                                      replacement_bundle_actor)
from oot_rando.game.randomizer_categories import candidate_category
from oot_rando.game.remake_world import ACTOR_ITEMS, actor_item, item_actor
from oot_rando.patching.event_patch import patch_event_params
from oot_rando.patching.repeatable_adapter import REPEATABLE
 
 
CUSTOM_RUPEE_SOURCES = ('Rupee (1)', 'Rupees (5)', 'Rupees (20)', 'Rupees (50)')
# Filler only: nothing here can open a location or break the logic.
CUSTOM_RUPEE_TARGETS = ('Rupee (1)', 'Rupees (5)', 'Rupees (20)', 'Rupees (50)', 'Rupees (200)',
                        'Deku Nuts (5)', 'Deku Stick (1)', 'Deku Seeds (30)', 'Bombs (5)', 'Bombchus (5)',
                        'Bombchus (10)', 'Arrows (5)', 'Arrows (10)', 'Arrows (30)', 'Recovery Heart',
                        'Remake: Magic Jar')
DEFAULT_ECONOMY_PRESET = 'vanilla'  # Default Economy preset for new seeds.

class EconomyPreset(NamedTuple):
    label: str
    description: str
    replacements: dict[str, str | tuple[str, ...]]


ECONOMY_PRESETS = {
    'vanilla': EconomyPreset('Vanilla', 'Leave all rupees unchanged.', {}),
    'better_rupees': EconomyPreset(
        'Better Rupees',
        'Upgrades rupees to the next tier.',
        {'Rupee (1)': 'Rupees (5)', 'Rupees (5)': 'Rupees (20)', 'Rupees (20)': 'Rupees (50)'}),
    'more_ammo': EconomyPreset(
        'More Ammo',
        'Replace green rupees with nuts, bombs, sticks, bombchus, arrows, and seeds.',
        {'Rupee (1)': ("Deku Nuts (5)", "Bombs (5)", "Deku Stick (1)", "Bombchus (5)", "Arrows (5)", "Deku Seeds (30)")}),
    'gold_rush': EconomyPreset(
        'Gold Rush', 'Gold Rupees everywhere!',
        {'Rupee*': 'Rupees (200)'}),
    'deku_sticks': EconomyPreset(
        'STICKS!',
        'Replace green rupees with Deku Sticks.',
        {'Rupee (1)': "Deku Stick (1)"}),
    'bombs': EconomyPreset(
        'Bombs',
        'Replace green rupees with bombs.',
        {'Rupee (1)': 'Bombs (5)'}),
    # Rules come from ``custom_rupee_replacements`` (the GUI panel), not from this table.
    'custom': EconomyPreset('Custom', 'Choose the replacements of each rupee yourself.', {}),
}
ECONOMY_DESCRIPTION = 'Choose how rupee rewards are changed by the selected preset.'


def economy_preset_tooltip():
    """Tooltip text with the setting summary and every preset description."""
    descriptions = '\n'.join(
        f'• {preset.label}: {preset.description}' for preset in ECONOMY_PRESETS.values())
    return f'Rupee Mania!\n{ECONOMY_DESCRIPTION}\n\n{descriptions}'

_MAP_ITEM_KEYS = ('Drop__DropActor', 'Drop__DropActor_Substitute')
_SHOP_ITEM_PREFIX = 'ScrubBusiness_ShopItemActorName'
_DROP_GLOBAL = 'GameParameter/DropGlobalParam/Default.game__drop__DropGlobalParam.bgyml'


class _DropGlobalByml(Byml):
    def value(self, typ, off):
        # The global parameter contains opaque typed arrays unrelated to these edits.
        if typ == 0x20:
            return (typ, self.u32(off))
        return super().value(typ, off)


def _load_byml(raw, resource):
    try:
        return byml_codec.load(raw)
    except (IndexError, struct.error, ValueError) as error:
        raise ValueError(f'Failed to decode BYML {resource}: {error}') from error


def economy_replacements(economy_preset='vanilla', custom_rupee_replacements=None):
    """Replacement rules selected by the seed's Economy preset."""
    if economy_preset == 'custom':
        if not custom_rupee_replacements:
            return ECONOMY_PRESETS['custom'].replacements
        return {src: (tuple(targets) if isinstance(targets, (list, tuple)) else targets) for src, targets in custom_rupee_replacements.items() if src in CUSTOM_RUPEE_SOURCES and targets}
    try:
        return ECONOMY_PRESETS[economy_preset].replacements
    except KeyError as error:
        raise ValueError(f'Unknown Economy preset: {economy_preset}') from error


def _canonical_actor(actor):
    if actor.endswith('_GS') and actor[:-3] in WORLD_CANONICAL:
        return WORLD_CANONICAL[actor[:-3]]
    if is_derived(actor):
        return canonical_of(actor)
    return WORLD_CANONICAL.get(actor, actor)


def _actor_form(actor, default='chest'):
    if actor.startswith(SHOP_PREFIX):
        return 'shop'
    if (actor in WORLD_CANONICAL or actor.startswith(('Obj_', WORLD_PREFIX, WATER_PREFIX, DROP_PREFIX,
                                                        WATER_DROP_PREFIX))):
        return 'world'
    return default


def _matching_rule(item, replacements):
    for pattern, targets in replacements.items():
        if fnmatchcase(item, pattern):
            return pattern, targets
    return None, None


def _target_options(targets):
    if isinstance(targets, str):
        return (targets,)
    if isinstance(targets, (list, tuple)):
        if not targets or any(not isinstance(target, str) or not target for target in targets):
            raise ValueError('Replacement target lists must contain at least one non-empty item name.')
        return tuple(targets)
    raise TypeError('Replacement targets must be item names or lists of item names.')


def replacement_item(item, replacements):
    """Return the first target of the first matching rule, without advancing a cycle."""
    _, targets = _matching_rule(item, replacements)
    return _target_options(targets)[0] if targets is not None else None


class ReplacementCycle:
    """Give each source one target, cycling list-valued rules in encounter order."""

    def __init__(self, replacements):
        self.replacements = replacements
        self.positions = {}
        self.assigned = {}

    def next_target(self, item, key=None, accept=None):
        """Target of ``item``, or None without a rule or an accepted target.

        Sources sharing a ``key`` (both ages of a map actor) share their target.
        ``accept`` tells whether a location can hold a target.
        """
        pattern, targets = _matching_rule(item, self.replacements)
        if targets is None:
            return None
        if key is not None and (key, item) in self.assigned:
            return self.assigned[key, item]
        options = _target_options(targets)
        start = self.positions.get(pattern, 0)
        for position in range(start, start + len(options)):
            target = options[position % len(options)]
            if accept is None or accept(target):
                self.positions[pattern] = position + 1
                if key is not None:
                    self.assigned[key, item] = target
                return target
        return None


def keeps_rupee_income(replacements):
    """Whether green, blue or red rupees stay obtainable: shops must remain payable."""
    for item in ('Rupee (1)', 'Rupees (5)', 'Rupees (20)'):
        _, targets = _matching_rule(item, replacements)
        if targets is None or any(target.startswith(('Rupee (', 'Rupees (')) for target in _target_options(targets)):
            return True
    return False


def replacement_actor(actor, folder, replacements, form=None, replacement_cycle=None, key=None):
    """Return the matching replacement actor in the same form, or ``actor``."""
    item = actor_item(_canonical_actor(actor), folder)
    target = replacement_item(item, replacements)
    if target is None:
        return actor
    if replacement_cycle is not None:
        target = replacement_cycle.next_target(item, key)
    return _target_actor(actor, folder, target, form or _actor_form(actor))


def _target_actor(actor, folder, target, form):
    target_actor = item_actor(target, folder)
    return (replacement_bundle_actor(target_actor, form)
            or form_actor(target_actor, form, skulltula_drop=actor.endswith('_GS')))


def is_replacement(before, after, folder, replacements):
    """Whether the rules allow ``before`` to have become ``after``."""
    _, targets = _matching_rule(actor_item(_canonical_actor(before), folder), replacements)
    if targets is None:
        return False
    for target in _target_options(targets):
        for form in ('chest', 'event', 'world', 'drop', 'shop'):
            try:
                if _target_actor(before, folder, target, form) == after:
                    return True
            except (KeyError, ValueError):
                continue
    return False


def _identity(index, actor):
    return str(actor['Hash']) if actor.get('Hash') is not None else f'#{index}'


def patch_map_items(raw, path, replacements, required_derived=None, replacement_cycle=None, vanilla=None,
                    owned=frozenset(), excluded_hashes=frozenset(), record=None):
    """Replace item actors in map pickups, object drops, and scrub item fields.

    ``vanilla``: the game's own map; a value that differs from it was written by
    the seed and stays. ``owned``: ``(path, hash, field)`` of shuffled rewards,
    which stay even when equal to the game's. ``record`` collects
    ``[index, field, before, after, hash]``.
    """
    if not replacements:
        return raw, 0
    replacement_cycle = replacement_cycle or ReplacementCycle(replacements)
    try:
        root = Byml(raw).root
        original = root if vanilla is None or vanilla == raw else Byml(vanilla).root
    except (IndexError, struct.error, ValueError) as error:
        raise ValueError(f'Failed to decode map BYML {path}: {error}') from error
    folder = path.split('/')[1] if len(path.split('/')) > 2 else ''
    originals = {_identity(i, a): a for i, a in enumerate(original.get('Actors', [])) if isinstance(a, dict)}
    edits = []
    for index, actor in enumerate(root.get('Actors', [])):
        if not isinstance(actor, dict):
            continue
        ident = _identity(index, actor)
        source = originals.get(ident)
        if source is None or ident in excluded_hashes:
            continue
        dynamic = actor.get('Dynamic') if isinstance(actor.get('Dynamic'), dict) else {}
        fields = [('Gyaml', actor.get('Gyaml'), source.get('Gyaml'), None)]
        for key, value in dynamic.items():
            if key in _MAP_ITEM_KEYS:
                form = 'drop' if candidate_category(actor) in REPEATABLE else None
            elif key.startswith(_SHOP_ITEM_PREFIX):
                form = 'event'
            else:
                continue
            fields.append((key, value, (source.get('Dynamic') or {}).get(key), form))
        for field, before, shipped, form in fields:
            if not isinstance(before, str) or before != shipped or (path, ident, field) in owned:
                continue
            after = replacement_actor(before, folder, replacements, form=form,
                                      replacement_cycle=replacement_cycle, key=('map', ident, field))
            if after == before:
                continue
            location = ('Actors', index, 'Gyaml') if field == 'Gyaml' else ('Actors', index, 'Dynamic', field)
            edits.append({'path': location, 'before': before, 'after': after})
            if required_derived is not None and is_derived(after):
                required_derived.add(after)
            if record is not None:
                record.append([index, field, before, after, ident])
    return (patch_strings(raw, edits) if edits else raw), len(edits)


def patch_event_items(raw, replacements, resource_path=None, replacement_cycle=None, vanilla=None,
                      owned=frozenset(), record=None):
    """Replace item actors in flowchart rewards; timeline-only cutscenes are unchanged.

    ``vanilla``, ``owned`` (``(path, event, param)``) and ``record``
    (``[event, param, before, after]``) as in :func:`patch_map_items`.
    """
    if not replacements:
        return raw, 0
    replacement_cycle = replacement_cycle or ReplacementCycle(replacements)
    from oot_rando.game.extra_sources import GIVE_PARAMS

    flow = parse_flow(raw)
    if flow.flowchart is None:
        if flow.timeline is None:
            raise ValueError(f'Event resource {resource_path!r} has neither a flowchart nor a timeline.')
        return raw, 0
    shipped = params_by_event(flow if vanilla is None or vanilla == raw else parse_flow(vanilla))
    # Language variants of a flow share their targets.
    name = (resource_path or '').rsplit('/', 1)[-1].split('.', 1)[0]
    edits = []
    for event in flow.flowchart.events:
        params = getattr(event.data, 'params', None)
        if params is None:
            continue
        for key in GIVE_PARAMS:
            before = params.data.get(key)
            if (not isinstance(before, str) or (shipped.get(event.name) or {}).get(key) != before
                    or (resource_path, event.name, key) in owned):
                continue
            after = replacement_actor(before, '', replacements, form='event', replacement_cycle=replacement_cycle,
                                      key=('event', name, event.name, key))
            if after != before:
                edits.append((event.name, key, before, after))
                if record is not None:
                    record.append([event.name, key, before, after])
    return (patch_event_params(raw, edits) if edits else raw), len(edits)


def owned_sources(plan, maps):
    """Fields of the shuffled rewards and fixed progressive sources: the seed's own.

    ``maps``: the game's maps by path (``{'root': ...}``)."""
    owned = set()
    for placement in plan['placements'] + plan['progressive']['natives']:
        for patch in placement['patches']:
            if 'event' in patch:
                owned.add((patch['resource'], patch['event'], patch['param']))
            else:
                index = patch['path'][1]
                actor = maps[patch['resource']]['root']['Actors'][index]
                owned.add((patch['resource'], _identity(index, actor), patch['path'][-1]))
    return frozenset(owned)


def _source_actor_names(replacements):
    names = set()
    prefixes = (WORLD_PREFIX, WATER_PREFIX, DROP_PREFIX, WATER_DROP_PREFIX, SHOP_PREFIX)

    def include(actor, world=None):
        names.add(actor)
        names.update(prefix + actor for prefix in prefixes)
        if world:
            names.add(world)
            names.add(world + '_GS')

    for actor, item in ACTOR_ITEMS.items():
        if replacement_item(item, replacements) is None:
            continue
        include(actor, NATIVE_WORLD.get(actor))
    for actor, world in NATIVE_WORLD.items():
        if replacement_item(actor_item(actor, ''), replacements) is not None:
            include(actor, world)
    return names


def apply_resource_replacements(members, raw_maps, extra_raw, dictionaries, read, replacements, seed=None,
                                raw_cache=None, owned=frozenset()):
    """Apply configured replacements to the vanilla rewards of all maps and event flows."""
    if not replacements:
        return {'map_fields': 0, 'event_parameters': 0}
    sources = _source_actor_names(replacements)
    if not sources:
        raise ValueError('No game item actors match the configured replacement source names.')
    needles = tuple(actor.encode('utf-8') for actor in sources)
    counts = {'map_fields': 0, 'event_parameters': 0}
    required_derived, environment_actors = set(), set()
    records = {'maps': {}, 'events': {}}
    cycle = ReplacementCycle(replacements)

    def shipped(path):
        raw = (raw_cache or {}).get(path)
        return decompress(read(path), dictionaries) if raw is None else raw

    map_paths = [p for p in sorted(members) if p.startswith('Banc/') and p.endswith('.bcett.byml.zs')]
    originals = {path: shipped(path) for path in map_paths}
    parsed = {}
    for path in map_paths:
        try:
            parsed[path] = Byml(raw_maps.get(path, originals[path])).root.get('Actors', [])
        except (IndexError, struct.error, ValueError) as error:
            raise ValueError(f'Failed to decode map BYML {path}: {error}') from error

    # One green rupee left vanilla by the seed keeps its place, in every age variant.
    excluded = set()
    greg_exception = None
    if seed is not None:
        green = {}
        for path, actors in parsed.items():
            for actor in actors:
                if (isinstance(actor, dict) and actor.get('Gyaml') == 'Obj_Rupee_Green'
                        and actor.get('Hash') is not None
                        and (path, str(actor['Hash']), 'Gyaml') not in owned):
                    green.setdefault(str(actor['Hash']), []).append(path)
        if green:
            chosen = Random(seed).choice(sorted(green))
            greg_exception = (green[chosen], chosen)
            excluded.add(chosen)

    for path in map_paths:
        for actor in parsed[path]:
            if (isinstance(actor, dict) and candidate_category(actor) in REPEATABLE
                    and isinstance(actor.get('Gyaml'), str)):
                environment_actors.add(actor['Gyaml'])
        current = raw_maps.get(path, originals[path])
        if not any(actor in current for actor in needles):
            continue
        record = []
        changed, count = patch_map_items(current, path, replacements, required_derived, cycle,
                                         vanilla=originals[path], owned=owned, excluded_hashes=excluded,
                                         record=record)
        if count:
            raw_maps[path] = changed
            records['maps'][path] = record
            counts['map_fields'] += count
    for path in sorted(members):
        if not (path.startswith('Event/EventFlow/') and path.endswith('.bfevfl.zs')):
            continue
        current = extra_raw.get(path)
        original = None
        if current is None:
            current = original = shipped(path)
        if not any(actor in current for actor in needles):
            continue
        record = []
        changed, count = patch_event_items(current, replacements, path, cycle,
                                           vanilla=shipped(path) if original is None else original,
                                           owned=owned, record=record)
        if count:
            extra_raw[path] = changed
            records['events'][path] = record
            counts['event_parameters'] += count
    counts['derived_actors'] = sorted(required_derived)
    counts['environment_actors'] = sorted(environment_actors)
    counts['edits'] = records
    counts['greg_exception'] = greg_exception
    return counts


def relabel_tracker(tracking, plan, stats):
    """Name the replaced reward of the checks the seed leaves vanilla."""
    from oot_rando.game.tracking_metadata import reward_label

    shuffled = {placement['id'] for placement in plan['placements']}
    maps = {(path, row[4], row[1]): row[3] for path, rows in stats['edits']['maps'].items() for row in rows}
    events = {(path, row[0], row[1]): row[3] for path, rows in stats['edits']['events'].items() for row in rows}
    updated = 0
    for gid, entry in plan['matches'].items():
        row = tracking['checks'].get(gid)
        if gid in shuffled or row is None:
            continue
        for variant in entry.get('variants', []):
            if 'event' in variant:
                after = events.get((variant['resource'], variant['event'], variant['param']))
            else:
                after = maps.get((variant['resource'], str(entry.get('hash')),
                                  variant.get('field', 'Drop__DropActor')))
            if after is None:
                continue
            item = actor_item(_canonical_actor(after), entry.get('folder', ''))
            row['item'], row['reward'] = item, reward_label(item)
            updated += 1
            break
    return updated


def _build_derived_actors(actors, members, extra_raw, new_files, dictionaries, read, report):
    from oot_rando.game.item_forms import add_rsdb_rows, build_pack, is_derived
    from oot_rando.patching.soul_adapter import RSDB_FILES

    actors = sorted({actor for actor in actors if is_derived(actor)
                     and 'Pack/Actor/' + actor + '.pack.zs' not in members
                     and 'Pack/Actor/' + actor + '.pack.zs' not in new_files})
    if not actors:
        return []
    report(f'Building {len(actors)} replacement actors…')

    def read_pack(actor):
        path = 'Pack/Actor/' + actor + '.pack.zs'
        if path in new_files:
            return sarc(new_files[path][0])
        if path in extra_raw:
            return sarc(extra_raw[path])
        return sarc(decompress(read(path), dictionaries)) if path in members else None

    for actor in actors:
        try:
            new_files['Pack/Actor/' + actor + '.pack.zs'] = build_pack(actor, read_pack, byml_codec)
        except (IndexError, struct.error, ValueError) as error:
            raise ValueError(f'Failed to build derived actor {actor}: {error}') from error
    documents = {name: _load_byml(extra_raw[path] if path in extra_raw
                                  else decompress(read(path), dictionaries), path)
                 for name, path in RSDB_FILES.items()}
    add_rsdb_rows({name: document['root'] for name, document in documents.items()}, actors)
    for name, path in RSDB_FILES.items():
        extra_raw[path] = byml_codec.dump(documents[name])
    return actors


def _patch_drop_pack(raw, pack_path, replacements, replacement_cycle):
    from oot_rando.patching.repeatable_adapter import ACTOR_DROP_TYPE, RUPEE_DROP_TYPE

    files = sarc(raw)
    changed = 0
    required_derived = set()

    def walk(value, member, path=()):
        nonlocal changed
        if isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, member, path + (index,))
            return
        if not isinstance(value, dict):
            return
        actor_ref = value.get('DropActorName')
        prefix, suffix = 'Work/Actor/', '.engine__actor__ActorParam.gyml'
        if isinstance(actor_ref, str) and actor_ref.startswith(prefix) and actor_ref.endswith(suffix):
            actor = actor_ref[len(prefix):-len(suffix)]
            target = replacement_actor(actor, '', replacements, form='drop', replacement_cycle=replacement_cycle)
            if target != actor:
                value['DropActorName'] = prefix + target + suffix
                value['Type'] = byml_codec.U32(
                    RUPEE_DROP_TYPE if target.startswith('Obj_Rupee_') else ACTOR_DROP_TYPE)
                if is_derived(target):
                    required_derived.add(target)
                changed += 1
        for key, child in value.items():
            walk(child, member, path + (key,))

    for member, member_raw in files.items():
        if (not member.endswith('.bgyml') or member_raw[:2] not in (b'YB', b'BY')
                or b'DropActorName' not in member_raw):
            continue
        document = _load_byml(member_raw, f'{pack_path}:{member}')
        walk(document['root'], member)
        patched = byml_codec.dump(document)
        if patched != member_raw:
            files[member] = patched
    return byml_codec.build_sarc(files), changed, required_derived


def _patch_environment_drops(members, actors, extra_raw, new_files, dictionaries, read, replacements,
                             replacement_cycle):
    changed = packs = 0
    required_derived = set()

    paths = {'Pack/Actor/' + actor + '.pack.zs' for actor in actors}
    paths.update(path for path in new_files if path.startswith('Pack/Actor/') and path.endswith('.pack.zs'))
    for path in sorted(paths):
        if path in new_files:
            raw, template = new_files[path]
        elif path in extra_raw:
            raw, template = extra_raw[path], None
        elif path in members:
            raw, template = decompress(read(path), dictionaries), None
        else:
            continue
        patched, count, derived = _patch_drop_pack(raw, path, replacements, replacement_cycle)
        if count:
            if path in new_files:
                new_files[path] = (patched, template)
            else:
                extra_raw[path] = patched
            changed += count
            packs += 1
            required_derived.update(derived)
    return {'drop_table_items': changed, 'drop_packs': packs}, required_derived


def _patch_global_drop_substitutions(raw, replacements):
    """Replace fallback actors without changing the resource lottery or its conditions."""
    root = _DropGlobalByml(raw).root
    settings = root['DropLotteryMasterData']['ReplaceSetting']
    cycle = ReplacementCycle(replacements)
    edits, derived = [], set()
    prefix, suffix = 'Work/Actor/', '.engine__actor__ActorParam.gyml'
    for i, setting in enumerate(settings):
        for j, entry in enumerate(setting['ReplaceActor']):
            before = entry['ReplaceActor']
            if not isinstance(before, str) or not before.startswith(prefix) or not before.endswith(suffix):
                raise ValueError('Unexpected global drop replacement actor reference.')
            actor = before[len(prefix):-len(suffix)]
            target = replacement_actor(actor, '', replacements, form='drop', replacement_cycle=cycle)
            if target != actor:
                edits.append({'path': ('DropLotteryMasterData', 'ReplaceSetting', i, 'ReplaceActor', j,
                                       'ReplaceActor'),
                              'before': before, 'after': prefix + target + suffix})
                if is_derived(target):
                    derived.add(target)
    return (patch_strings(raw, edits, byml_type=_DropGlobalByml) if edits else raw), len(edits), derived


def apply_to_generation(nup, members, raw_maps, extra_raw, plain_raw, new_files, dictionaries, read, report,
                        economy_preset=DEFAULT_ECONOMY_PRESET, custom_rupee_replacements=None, raw_cache=None,
                        seed=None, owned=frozenset()):
    """Replace the vanilla rewards of the generation and build required actor resources."""
    replacements = economy_replacements(economy_preset, custom_rupee_replacements=custom_rupee_replacements)
    if not replacements:
        return None
    report('Applying manual item replacements…')
    stats = apply_resource_replacements(
        members, raw_maps, extra_raw, dictionaries, lambda path: nup.read(members[path]), replacements,
        seed=seed, raw_cache=raw_cache, owned=owned)
    environment_actors = stats.pop('environment_actors')
    drop_stats, drop_derived = _patch_environment_drops(
        members, environment_actors, extra_raw, new_files, dictionaries, read, replacements,
        ReplacementCycle(replacements))
    stats.update(drop_stats)
    global_raw = plain_raw[_DROP_GLOBAL] if _DROP_GLOBAL in plain_raw else read(_DROP_GLOBAL)
    global_raw, count, global_derived = _patch_global_drop_substitutions(global_raw, replacements)
    if count:
        plain_raw[_DROP_GLOBAL] = global_raw
    stats['drop_substitutions'] = count
    actors = stats.pop('derived_actors') + sorted(drop_derived | global_derived)
    stats['derived_actors'] = _build_derived_actors(
        actors, members, extra_raw, new_files, dictionaries, read, report)
    return {'configured': dict(replacements), **stats}
