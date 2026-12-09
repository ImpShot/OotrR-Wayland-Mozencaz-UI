"""Where each check stands in the game's maps, for the tracker's map view.

Every source the full randomizer knows keeps its variants: the map layout it was found in
(``Banc/<Area>/<Map>_Static|_Dynamic.bcett.byml.zs``), the actor's index there and, already, its
``position`` (the actor's ``Translate``, x, y, z in metres). A check's places are those positions,
taken while the player's own game is read for the seed: nothing from the game is shipped, and no
position is copied into the repository. A variant without a position is looked up in its layout.

The seed's ``checks.json`` carries them as ``places`` on each check row:
``[{"map": "KokiriForest_Child", "area": "KokiriForest", "age": "child", "x": .., "y": .., "z": ..}]``
(one place per map, child and adult maps apart; ``age`` is None for a map both ages share).
Checks with no actor in a map (NPC gifts, songs, events) have no ``places``.
"""
import math
import re

LAYOUT = re.compile(r'^Banc/([^/]+)/(.+?)_(?:Static|Dynamic)\.bcett\.byml\.zs$')


def map_of(resource):
    """``(area, map name)`` of a layout path, or None for anything else."""
    found = LAYOUT.match(resource or '')
    return (found.group(1), found.group(2)) if found else None


def map_age(name):
    """Age of a map by its name (as remake_world.map_age): None for a map both ages share."""
    return 'child' if '_Child' in name else 'adult' if '_Adult' in name else None


def position(actor):
    """The actor's ``Translate`` as three finite floats, or None."""
    value = actor.get('Translate') if isinstance(actor, dict) else None
    if not isinstance(value, list) or len(value) != 3:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value):
        return None
    return tuple(float(v) for v in value)


def cached(read_root):
    """``read_root`` (layout path -> decoded BYML root) that decodes each layout once."""
    roots = {}

    def read(path):
        if path not in roots:
            roots[path] = read_root(path)
        return roots[path]
    return read


def places(entry, read_root=None):
    """The places of one source entry (its ``variants``), one per map, in map order. ``read_root``
    (layout path -> decoded BYML root) is only used for a variant that carries no position."""
    found = {}
    for variant in entry.get('variants') or ():
        resource, index = variant.get('resource'), variant.get('index')
        where = map_of(resource)
        if not where:
            continue
        area, name = where
        if name in found:
            continue
        point = position({'Translate': variant.get('position')})
        if point is None and read_root and type(index) is int and index >= 0:
            try:
                actors = read_root(resource).get('Actors') or []
            except Exception:   # one unreadable layout must not cost the other checks their places
                actors = []
            point = position(actors[index]) if index < len(actors) else None
        if point:
            found[name] = {'map': name, 'area': area, 'age': map_age(name),
                           'x': round(point[0], 3), 'y': round(point[1], 3), 'z': round(point[2], 3)}
    return [found[name] for name in sorted(found)]


def attach(rows, matches, read_root=None):
    """Add ``places`` to the catalogue rows whose source has an actor in a map; returns how many."""
    count = 0
    for row in rows:
        entry = matches.get(row.get('id'))
        if not entry:
            continue
        found = places(entry, read_root)
        if found:
            row['places'] = found
            count += 1
    return count


# ---- Gold Skulltulas left in place -----------------------------------------------------------
# With Gold Skulltulas not shuffled, the seed's check list has only the logic's rows for them
# ("ap#KF GS Know It All House"), with no actor and so no place. The game still has every Gold
# Skulltula in its maps, and the full randomizer reads them (source "skulltula"). Each is only
# known by its area, not by its logic name, so: an area with one Gold Skulltula gives its row
# that place; the others are kept as "spots" that the pin editor names (map_pins).

def skulltula_spots(extra, data, skip=()):
    """Places of the game's Gold Skulltulas that are not checks of the seed (``skip``: the ids
    that are). Each spot: map/area/x/y/z, ``kind`` "skulltula", ``folder`` and ``candidates``
    (the logic names of its area's Gold Skulltulas)."""
    from oot_rando.game.extra_sources import KNOWN_SOURCE_LOCATIONS
    from oot_rando.game.remake_world import FOLDER_AREAS
    names = {}
    for location in data.location_table:
        if data.location_type(location) != 'GS Token':
            continue
        areas = data.location_areas(location) or ()
        if 'Master Quest' in areas and 'Vanilla' not in areas:
            continue
        for folder, folder_areas in FOLDER_AREAS.items():
            if set(areas) & set(folder_areas):
                names.setdefault(folder, []).append(location)
    spots = []
    for gid, entry in sorted((extra or {}).items()):
        if entry.get('source') != 'skulltula' or gid in skip:
            continue
        candidates = ([KNOWN_SOURCE_LOCATIONS[gid]] if gid in KNOWN_SOURCE_LOCATIONS
                      else sorted(names.get(entry.get('folder'), ())))
        for place in places(entry):
            spots.append(dict(place, kind='skulltula', id=gid, folder=entry.get('folder'), candidates=candidates))
    return spots


def attach_spots(rows, spots):
    """Give each logic row of a Gold Skulltula the place of its spot when the spot can only be
    that one (the only Gold Skulltula of its area). Returns the spots left to name by hand."""
    by_id = {row['id']: row for row in rows}
    per_folder = {}
    for spot in spots:
        per_folder.setdefault(spot['folder'], set()).add(spot['id'])
    left = []
    for spot in spots:
        candidates = spot['candidates']
        single = len(candidates) == 1 and (len(per_folder[spot['folder']]) == 1
                                           or spot['id'] in _known_ids())
        row = by_id.get('ap#' + candidates[0]) if single else None
        if row is None:
            left.append(spot)
            continue
        place = {k: spot[k] for k in ('map', 'area', 'age', 'x', 'y', 'z')}
        row['places'] = [p for p in row.get('places') or () if p.get('map') != place['map']] + [place]
        row['spot_id'] = spot['id']          # its actor: the save's flag for it (tracking_metadata)
    return left


def spot_flag(spot_id):
    """The save flag (Bool64bitKey hash) of a spot's actor: the number its id ends with."""
    tail = str(spot_id or '').rsplit('#', 1)[-1]
    return tail if tail.isdigit() else None


def named_spots(rows, spots, pins, reach=4.0):
    """{logic row id: spot id} for the Gold Skulltulas the pin editor placed: the spot saved with
    the pin, else the nearest spot of that name's area within ``reach`` metres (a pin placed by
    hand, before spots were saved with pins)."""
    result = {}
    for row in rows:
        if not str(row.get('id', '')).startswith('ap#'):
            continue
        name = row.get('name')
        for checks in pins.pins.values():
            fix = checks.get(name)
            if not fix or not fix.get('maps') or 'x' not in fix or 'z' not in fix:
                continue
            spot = fix.get('spot')
            if not spot:
                maps = {_one_age(m) for m in fix['maps']}     # the young and adult maps of an area are one
                near = [(math.hypot(s['x'] - fix['x'], s['z'] - fix['z']), s['id']) for s in spots or ()
                        if name in s.get('candidates', ()) and _one_age(s['map']) in maps]
                near = [n for n in near if n[0] <= reach]
                spot = min(near)[1] if near else None
            if spot:
                result[row['id']] = spot
    return result


def _known_ids():
    from oot_rando.game.extra_sources import KNOWN_SOURCE_LOCATIONS
    return KNOWN_SOURCE_LOCATIONS


def _one_age(map_name):
    return re.sub(r'_(?:Child|Adult)(?=_|$)', '', map_name or '')


# ---- NPC gifts and other event rewards --------------------------------------------------------
# An NPC gift's source is the NPC's conversation script (``EventFlow/<stem>.bfevfl``), not an
# actor, so it has no place of its own. The script is usually named after the NPC's actor
# (``Npc_SkullKid_Child``), which stands in one area's layouts: that is where the gift is got.

EVENT_SOURCES = ('npc', 'scrub', 'fairy', 'quest', 'song')
# Scripts not named after their NPC, or NPCs standing in several areas: the NPC to look for and
# the area (map folder) it gives the item in. The trade quests (Child / Adult Trading).
EVENT_ACTORS = {
    'Goto_HyruleCastle': ('Npc_Hylia_Malon_Child', 'HyruleCastle'),     # Malon's Weird Egg
    'Dm_HrlCastle_0050': ('Npc_Hylia_Zelda_Child', 'HyruleCastle'),     # Zelda's Letter
    'Npc_Hylia_049_Adult': ('Npc_Hylia_049_Adult', 'KakarikoVillage'),  # Anju's Pocket Egg and cucco trade
    'Dm_DeathMtTrail_0050': ('Npc_Goron_Biggoron_Adult', None),         # Biggoron's Claim Check
}


def actor_index(maps):
    """{actor name: [(layout path, x, y, z)]} of every actor in the scanned layouts."""
    index = {}
    for path, layout in (maps or {}).items():
        root = layout.get('root') if isinstance(layout, dict) else None
        for actor in (root or {}).get('Actors') or ():
            name = actor.get('Gyaml') if isinstance(actor, dict) else None
            point = position(actor)
            if name and point:
                index.setdefault(name, []).append((path, *point))
    return index


def event_places(matches, maps):
    """{check id: places} for the event rewards (NPC gifts…) whose NPC stands in the layouts,
    once per map and all in one area; an NPC found in several spots or areas is left out."""
    index = actor_index(maps)
    result = {}
    for gid, entry in (matches or {}).items():
        if entry.get('source') not in EVENT_SOURCES:
            continue
        stems = {re.sub(r'\..*$', '', str(v.get('resource', '')).rsplit('/', 1)[-1]) for v in entry.get('variants') or ()}
        found = []
        for stem in stems:
            actor, area = EVENT_ACTORS.get(stem, (stem, None))
            found += [hit for hit in index.get(actor, ()) if area is None or (map_of(hit[0]) or ('',))[0] == area]
        if not found:
            continue
        per_map = {}
        for path, x, y, z in found:
            where = map_of(path)
            if where:
                per_map.setdefault(where, set()).add((round(x, 1), round(y, 1), round(z, 1)))
        if not per_map or len({area for area, _ in per_map}) != 1 or any(len(p) != 1 for p in per_map.values()):
            continue
        result[gid] = [{'map': name, 'area': area, 'age': map_age(name),
                        'x': round(x, 3), 'y': round(y, 3), 'z': round(z, 3)}
                       for (area, name), points in sorted(per_map.items(), key=lambda i: i[0][1])
                       for x, y, z in points]
    return result
