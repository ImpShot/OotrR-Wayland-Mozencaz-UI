"""What the tracker's map view draws: one marker per spot, its colour and shape, and where it goes.

Pure Python (no Tk): the map tab in ``gui/map_view.py`` only draws what this module decides.

Colours (as in PopTracker / EmoTracker, so randomizer players read them at a glance):

=========== ======= ===================================================================
status      colour  meaning
=========== ======= ===================================================================
available   green   in logic with what you have
inspectable blue    seen from where you can go (a shop item…), not reachable yet; you
                    can note what it holds
partial     orange  a marker of several checks: some available, some not
unknown     yellow  the logic cannot tell (filler-only checks, area-wide sources)
blocked     red     not in logic yet
cleared     grey    collected (read from the save) or ticked by hand
=========== ======= ===================================================================

Each status also has its own shape inside the square, for colour-blind players.
"""
from collections import defaultdict
from dataclasses import dataclass, field
import math
import re

from oot_rando.tracker import item_picker

STATUSES = ('available', 'inspectable', 'partial', 'unknown', 'blocked', 'cleared')
COLOURS = {'available': '#2fb344', 'inspectable': '#3b82f6', 'partial': '#f08c2e',
           'unknown': '#e8c32a', 'blocked': '#d63939', 'cleared': '#8a8f98'}
SHAPES = {'available': 'dot', 'inspectable': 'eye', 'partial': 'half', 'unknown': 'question',
          'blocked': 'cross', 'cleared': 'tick'}
LABELS = {'available': 'Available', 'inspectable': 'Inspectable', 'partial': 'Partly available',
          'unknown': 'Logic unknown', 'blocked': 'Blocked', 'cleared': 'Cleared'}

# Checks whose item can be seen before it can be reached. Start with the obvious ones and grow
# the list as players confirm others in game (Master Checklist).
INSPECTABLE_CATEGORIES = {'full_shop'}
# Single checks seen before they can be reached: the item stands in plain view (Ryan, 07/12).
INSPECTABLE_CHECKS = {'Kak Windmill Freestanding PoH', 'Graveyard Freestanding PoH'}
INSPECTABLE = INSPECTABLE_CATEGORIES | INSPECTABLE_CHECKS
SHOP_CATEGORIES = ('full_shop',)
SHOP_ITEM = re.compile(r'\s+Item\s+\d+$', re.I)           # "KF Shop Item 7" -> the shop "KF Shop"
SHOP_NUMBER = re.compile(r'Item\s+(\d+)$', re.I)

FLOOR_SLACK = 12.0          # metres: see assign_floors
GROUP_RADIUS = 1.5          # metres: checks this close share one marker (a shop's shelf…)


@dataclass
class Check:
    id: str
    name: str
    category: str
    logic: str
    map: str
    x: float
    z: float
    y: float = 0.0
    area: str = ''
    floor: str = ''              # a dungeon floor set by hand (map_pins), else worked out


@dataclass
class Marker:
    """One square on the map: one check, or several checks standing together."""
    map: str
    x: float
    z: float
    checks: list = field(default_factory=list)       # Check
    statuses: dict = field(default_factory=dict)     # check id -> status
    status: str = 'blocked'
    notes: dict = field(default_factory=dict)        # check id -> item noted by the player
    by_hand: bool = False        # a check here keeps no flag in the save: only a click clears it
    name: str = ''               # a group's own name (map_pins groups), else ''
    group: object = None         # the group's index on its map, else None

    @property
    def colour(self):
        return COLOURS[self.status]

    @property
    def shape(self):
        return SHAPES[self.status]

    def title(self):
        if self.name:
            return self.name
        if len(self.checks) == 1:
            return shown_name(self.checks[0].name)
        return f'{len(self.checks)} checks'

    def lines(self):
        """Tooltip lines: each check with its status and the item noted, if any."""
        out = []
        for check in self.checks:
            line = f'{check.name}: {LABELS[self.statuses[check.id]]}'
            if self.notes.get(check.id):
                line += f'  [{self.notes[check.id]}]'
            out.append(line)
        return out


def is_filler_only(row):
    return row.get('logic') == 'junk'


def is_inspectable(category, name, kinds=INSPECTABLE):
    """A check whose item can be seen first: its category (a shop shelf) or its own name in ``kinds``."""
    return bool(kinds) and (category in kinds or AGE_SUFFIX.sub('', name or '') in kinds)


def check_status(row, state, inspectable=INSPECTABLE):
    """Status of one check from its catalogue row and its tracker state (check_state)."""
    if state.get('completed'):
        return 'cleared'
    access = state.get('access', 'unknown')
    if access == 'available':
        return 'available'
    if is_inspectable(row.get('category'), row.get('name'), inspectable):
        # Seen but out of logic, not yet noted (a shop shelf): blue until the player picks
        # what it holds (item picker), then red until in logic. In logic: green (Ryan, 07/12).
        return 'inspectable'
    if access == 'blocked':
        return 'blocked'
    return 'unknown'                 # 'unknown', or 'partial' (an area-wide source that may be open)


def marker_status(statuses):
    """One status for several checks at one spot. Cleared checks no longer count, unless all are."""
    left = [s for s in statuses if s != 'cleared']
    if not left:
        return 'cleared'
    if all(s == 'available' for s in left):
        return 'available'
    if 'available' in left:
        return 'partial'
    for status in ('inspectable', 'unknown'):
        if status in left:
            return status
    return 'blocked'


def map_checks(rows, map_name, show_filler=False):
    """The checks with a place on ``map_name`` (one Check each)."""
    found = []
    for row in rows:
        if is_filler_only(row) and not show_filler:
            continue
        for place in row.get('places') or ():
            if place.get('map') == map_name:
                found.append(Check(row['id'], row.get('name') or row['id'], row.get('category', ''),
                                   row.get('logic', ''), map_name, place['x'], place['z'], place.get('y', 0.0),
                                   place.get('area', ''), place.get('floor', '')))
    return found


def map_status(rows, states, map_name, show_filler=False, inspectable=INSPECTABLE):
    """One status for a whole map, for the pin on a link to it: 'available' when every check left
    there is available, 'partial' when some are, 'unknown' when none are but some may be,
    'blocked' when none are, 'cleared' when all are done; None when the map has no checks."""
    by_id = {row['id']: row for row in rows}
    statuses = {c.id: check_status(by_id[c.id], states.get(c.id, {}), inspectable)
                for c in map_checks(rows, map_name, show_filler)}
    if not statuses:
        return None
    left = [s for s in statuses.values() if s != 'cleared']
    if not left:
        return 'cleared'
    available = sum(s == 'available' for s in left)
    if available:
        return 'available' if available == len(left) else 'partial'
    return 'unknown' if 'unknown' in left else 'blocked'    # as its checks show: maybe, or not yet


def group(checks, radius=GROUP_RADIUS):
    """Checks within ``radius`` metres of each other (on the ground: x, z) share one marker."""
    markers = []
    for check in sorted(checks, key=lambda c: (c.x, c.z, c.id)):
        for marker in markers:
            if math.hypot(marker.x - check.x, marker.z - check.z) <= radius:
                marker.checks.append(check)
                n = len(marker.checks)
                marker.x += (check.x - marker.x) / n
                marker.z += (check.z - marker.z) / n
                break
        else:
            markers.append(Marker(check.map, check.x, check.z, [check]))
    return markers


def markers(rows, states, map_name, notes=None, show_filler=False, inspectable=INSPECTABLE,
            floor=None, floor_of=None, radius=GROUP_RADIUS, groups=None, empty_groups=False):
    """Everything the map view draws on ``map_name``: Markers with their statuses. For a dungeon,
    ``floor_of(check)`` gives each check's floor and only ``floor``'s checks are drawn.

    ``groups`` (map_pins groups of this map) gather their checks into one named marker at the
    group's own place; ``empty_groups`` keeps a group that has no checks yet (pin editor). A group
    whose checks are all elsewhere (the other age's) is left out."""
    by_id = {row['id']: row for row in rows}
    notes = notes or {}
    checks = map_checks(rows, map_name, show_filler)
    if floor_of is not None:
        checks = [c for c in checks if floor_of(c) == floor]
    gathered = []
    for index, definition in enumerate(groups or ()):
        if definition.get('floor') and floor and definition['floor'] != floor:
            continue
        order = [list(pair) for pair in definition['checks']]       # listed as the group lists them
        members = sorted((c for c in checks if [c.area, c.name] in order), key=lambda c: order.index([c.area, c.name]))
        if members or (empty_groups and not order):    # a group of the other age's checks: not here
            gathered.append(Marker(map_name, definition['x'], definition['z'], members,
                                   name=definition['name'], group=index))
    inside = {id(c) for marker in gathered for c in marker.checks}
    keys = {tuple(pair) for definition in groups or () for pair in definition['checks']}
    checks = [c for c in checks if id(c) not in inside and (c.area, c.name) not in keys]
    shops = defaultdict(list)                   # a shop's shuffled shelves: one marker (Ryan, 01/12)
    if radius >= 0:
        for c in checks:
            if c.category in SHOP_CATEGORIES:
                shops[SHOP_ITEM.sub('', AGE_SUFFIX.sub('', c.name))].append(c)
    for shop, members in sorted(shops.items()):
        members.sort(key=lambda c: int(m.group(1)) if (m := SHOP_NUMBER.search(AGE_SUFFIX.sub('', c.name))) else 0)
        gathered.append(Marker(map_name, sum(c.x for c in members) / len(members),
                               sum(c.z for c in members) / len(members), members, name=shown_name(shop)))
    grouped = {id(c) for members in shops.values() for c in members}
    checks = [c for c in checks if id(c) not in grouped]
    result = gathered + group(checks, radius)    # radius < 0: every check its own square (pin editor)
    for marker in result:
        for check in marker.checks:
            state = states.get(check.id, {})
            # An item noted with the picker: the check reads like any other (green / red / grey).
            seen = () if item_picker.item_of(notes.get(check.id)) else inspectable
            marker.statuses[check.id] = check_status(by_id[check.id], state, seen)
            if state.get('untracked') and marker.statuses[check.id] != 'cleared':
                marker.by_hand = True
            if notes.get(check.id):
                marker.notes[check.id] = notes[check.id]
        marker.status = marker_status(marker.statuses.values()) if marker.statuses else 'cleared'
    return result


# ---- icons ----------------------------------------------------------------------------------

# The pictures a check can have (pin editor: right-click → Icon): key -> (label, pause-screen art
# in the player's game, None for the plain status square). The art is read from each player's
# own game file at run time, never shipped.
# Art named "Icon/…" is an item icon (UI/Tex/Icon/<name>.bntx.zs); a pair of art is drawn as the
# first with the second small in its corner (a chest with its boss key).
ICONS = {
    'square': ('Status square only', None),
    'chest': ('Chest', 'MapIconShopTreasure_00'),
    'map_chest': ('Chest (pause map style)', 'MapIconTreasure_00'),
    'boss_chest': ('Boss key chest', ('MapIconShopTreasure_00', 'Icon/Item_Dungeon_BossKey')),
    'small_key': ('Small key', 'Icon/Item_Dungeon_SmallKey'),
    'boss_key': ('Boss key', 'Icon/Item_Dungeon_BossKey'),
    'heart': ('Heart piece', 'MapIconCollectHeartPiece_00'),
    'skulltula': ('Gold Skulltula', 'MapIconCollectSkullSign_00'),
    'token': ('Gold Skulltula token', 'Icon/Item_Token_Gold'),
    'rupee': ('Rupee', 'Icon/Obj_Rupee_Green'),
    'boss': ('Boss', 'MapIconBoss_01'),
    'bean': ('Magic bean', 'MapIconMagicBean_00'),
    'fairy': ('Great Fairy', 'MapIconGreatFairy_00'),
    'shop': ('Shop', 'MapIconShopGeneral_00'),
    'mask': ('Mask shop', 'MapIconShopMask_00'),
    'minigame': ('Minigame', 'MapIconMiniGameTarget_00'),
    'sign': ('Sign', 'MapIconSign_00'),
}
ICON_ART = tuple(dict.fromkeys(a for _, art in ICONS.values() if art
                               for a in (art if isinstance(art, tuple) else (art,))))
OLD_ICONS = {'big_chest': 'boss_chest'}     # keys saved by earlier versions of the pin editor


def default_icon(category, name=''):
    """The icon a check gets until the pin editor sets one: from its category and name."""
    text = f'{category} {name}'.lower()
    if 'gs' in text.split('_') or 'skull' in text or 'token' in text or ' gs ' in f' {text} ':
        return 'skulltula'
    if 'heart' in text or 'poh' in text.replace('_', ' ').split():
        return 'heart'
    if 'boss' in text:
        return 'boss'
    if 'chest' in text:
        return 'chest'
    if 'shop' in text:
        return 'shop'
    if 'bean' in text:
        return 'bean'
    if 'fairy' in text:
        return 'fairy'
    if any(word in text for word in ('pot', 'rupee', 'grass', 'crate', 'rock', 'tree', 'freestanding')):
        return 'rupee'
    return 'square'


# ---- dungeon floors -------------------------------------------------------------------------

def assign_floors(checks, floors, extra=()):
    """{(x, z, y): floor name} for the checks of one dungeon.

    ``floors`` is [(name, contains)] bottom first, ``contains(x, z)`` telling whether a point is
    drawn on that floor (None when the images are not there yet). Floors overlap seen from above,
    so the height decides between the floors that contain a check: each floor's height is the
    median height of the checks only it contains, floors without one sit between their
    neighbours, and a check goes to the nearest of its floors (of all floors if none contains it:
    a boss room the map does not draw…). With no shapes at all, checks are split by height."""
    names = [name for name, _ in floors]
    points = list(dict.fromkeys((c.x, c.z, c.y) for c in checks))
    # ``extra``: checks placed by hand (pin editor). They get a floor from the same heights but
    # never move the others: a check dragged elsewhere left the other checks' floors as they were.
    others = [p for p in dict.fromkeys((c.x, c.z, c.y) for c in extra) if p not in set(points)]
    if not names:
        return {}
    if not points:
        points, others = others, []
    if not points:
        return {}
    inside = {p: [i for i, (_, contains) in enumerate(floors) if contains and contains(p[0], p[1])]
              for p in points}
    alone = defaultdict(list)
    for point, where in inside.items():
        if len(where) == 1:
            alone[where[0]].append(point[2])
    level = {i: sorted(ys)[len(ys) // 2] for i, ys in alone.items()}
    if not level:                                    # nothing to go by but height: even split
        heights = sorted(p[2] for p in points)
        for i in range(len(names)):
            level[i] = heights[min(len(heights) - 1, (2 * i + 1) * len(heights) // (2 * len(names)))]
    known = sorted(level)
    for i in range(len(names)):                      # floors without a height: between neighbours
        if i in level:
            continue
        below = [k for k in known if k < i]
        above = [k for k in known if k > i]
        if below and above:
            a, b = below[-1], above[0]
            level[i] = level[a] + (level[b] - level[a]) * (i - a) / (b - a)
        elif below:
            level[i] = level[below[-1]] + 5.0 * (i - below[-1])     # ~a storey
        else:
            level[i] = level[above[0]] - 5.0 * (above[0] - i)
    result = {}
    def nearest(where, y):
        return min(where, key=lambda i: (abs(level[i] - y), -i))
    for point in others:
        inside[point] = [i for i, (_, contains) in enumerate(floors) if contains and contains(point[0], point[1])]
    for point in points + others:
        best = nearest(range(len(names)), point[2])
        if inside[point]:
            own = nearest(inside[point], point[2])
            # a shape is a better guide than the height, unless that floor is far off in height
            # while another one is right there (a check over a hole, a slack pixel too many…)
            far = abs(level[own] - point[2]) - abs(level[best] - point[2])
            best = own if far < FLOOR_SLACK else best
        result[point] = names[best]
    return result


def floor_counts(checks, floor_of):
    """{floor: number of checks} (for the floor buttons)."""
    totals = defaultdict(int)
    for check in checks:
        totals[floor_of(check)] += 1
    return dict(totals)


def counts(found):
    """For the legend: how many checks are in each status, and for "partial" (a status only
    markers have) how many markers of several checks are partly available."""
    totals = defaultdict(int)
    for marker in found:
        for status in marker.statuses.values():
            totals[status] += 1
        if marker.status == 'partial':
            totals['partial'] += 1
    return dict(totals)


# ---- the list of maps -------------------------------------------------------------------------

def _words(name):
    return re.sub(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', name).replace('_', ' ').strip()


# Areas whose adult map is a different picture (Market: the ruins; Zora's Fountain: frozen;
# Gerudo Valley: the broken bridge): kept apart, and the age switch
# shows the map of the age chosen.
OWN_AGE_MAPS = ('Market', 'ZoraFountain', 'GerudoValley', 'KakarikoVillage')   # Kakariko: the adult's shooting gallery house


# Areas whose two ages are different maps of the game: (child map, adult map). Hyrule Castle's
# adult map is the grounds of Ganon's Castle.
AGE_PAIRS = (('HyruleCastle', 'GanonCastle'),)


def age_map(map_name, age):
    """The map an area shows at ``age`` ('child'/'adult'): its own map for OWN_AGE_MAPS and
    AGE_PAIRS, else ``map_name`` (one picture for both ages)."""
    for child, adult in AGE_PAIRS:
        if map_name in (child, adult):
            return adult if age == 'adult' else child
    base, sep, rest = map_name.partition('_Child') if '_Child' in map_name else map_name.partition('_Adult')
    if sep and base in OWN_AGE_MAPS and not rest:
        return f'{base}_{age.capitalize()}'
    return map_name


LINK_AGES = ('both', 'child', 'adult')


def link_ages(link):
    """'both', 'child' or 'adult': the age switch positions a link shows at."""
    return link.get('age') if link.get('age') in ('child', 'adult') else 'both'


def one_age(rows):
    """The child and adult maps of an area are nearly always the same picture, so the adult one
    (and its alternatives, e.g. KakarikoVillage_Adult_Alternative) folds into the child one, which
    the game names ``<Area>_Child``. Returns (rows with the places moved, {adult map: child map})."""
    names = {p.get('map') for row in rows for p in row.get('places') or () if p.get('map')}
    into = {}
    for name in names:
        base, sep, rest = name.partition('_Adult')
        if (sep and (not rest or rest.startswith('_')) and base + '_Child' in names
                and base not in OWN_AGE_MAPS):
            into[name] = base + '_Child'
        elif sep and rest.startswith('_') and base in OWN_AGE_MAPS:
            into[name] = base + '_Adult'         # an alternative of the adult's own picture
    if not into:
        return rows, into
    result = []
    for row in rows:
        places = row.get('places') or ()
        if any(p.get('map') in into for p in places):
            # A check found at either age has a place on both maps: keep one, the child map's own
            # (already right on that picture), else the first adult one.
            kept = [p for p in places if p.get('map') not in into]
            for p in places:
                if p.get('map') in into and not any(k.get('map') == into[p['map']] for k in kept):
                    kept.append(dict(p, map=into[p['map']]))
            row = dict(row, places=kept)
        result.append(row)
    return result, into


AGE = re.compile(r'_(Child|Adult)(?=_|$)')


def age_of(map_name):
    """'child', 'adult' or None (a dungeon: one map for both)."""
    found = AGE.search(map_name)
    return found.group(1).lower() if found else None


def pick_age(maps, adult):
    """One entry per area from map_list(..., ages=False): the map of the age chosen, else the
    other age's (an area only one age visits). Those get their age in the label."""
    chosen = {}
    want = 'adult' if adult else 'child'
    for name, label, count in maps:
        key = AGE.sub('', name)
        if key not in chosen or (age_of(name) == want and age_of(chosen[key][0]) != want):
            chosen[key] = (name, label, count)
    result = []
    for name, label, count in maps:
        if chosen.get(AGE.sub('', name), (None,))[0] == name:
            age = age_of(name)
            result.append((name, label + (f' ({age})' if age and age != want else ''), count))
    return result


AGE_SUFFIX = re.compile(r'\s*\((?:child|adult)\)$')


# Names shown as the remake calls them (the logic's names stay the checks' keys).
SHOWN_PREFIXES = (('Wasteland ', 'Mirage Desert '),)
SHOWN_REGIONS = {'Haunted Wasteland': 'Mirage Desert', 'Hounted Wasteland': 'Mirage Desert',
                 "Dodongo's Cavern": 'Dodongo Cavern'}
SHOWN_REGIONS.update({'Sacred Forest Meadow': 'Sacred Grove', 'Inside The Deku Tree': 'Great Deku Tree',
                      'Inside the Deku Tree': 'Great Deku Tree'})
SHOWN_WORDS = ((r"Dodongo'?s Cavern", 'Dodongo Cavern'),   # the official names, wherever they appear
               (r'Sacred Forest Meadow', 'Sacred Grove'),
               (r'(?<!Great )Deku Tree(?! Sprout)', 'Great Deku Tree'),   # regular expressions
               (r'(?<!Evil )Desert Colossus', 'Evil Desert Colossus'),
               (r'\bMarket\b', 'Hyrule Castle Town'),
               (r"Outside Ganon'?s Castle", "Ganondorf's Castle"))
# Whole check names shown otherwise (the logic and Archipelago keep theirs), before the words below.
SHOWN_NAMES = {'Market 10 Big Poes': 'Market Big Poes 2nd Reward'}    # team sheet, 01/12
SHOWN_REGIONS.update({"Ganon's Castle": "Inside Ganondorf's Castle", 'Ganons Castle': "Inside Ganondorf's Castle",
                      'Inside Ganon Castle': "Inside Ganondorf's Castle", 'Ganon Castle': "Ganondorf's Castle",
                      'Gerudo Training Ground': 'Gerudo Proving Grounds',
                      'Gerudo Training Grounds': 'Gerudo Proving Grounds'})


def area_of(map_name):
    """'GerudoFortress_Adult' -> 'GerudoFortress'."""
    return AGE.sub('', map_name or '').replace('_Alternative', '')


# Checks only one age can get, though their place is on both ages' maps (the logic needs an
# adult-only item). A pin's "Show on" still wins.
CHECK_AGES = {'GC Sign Puzzle Pass Chest': 'adult', 'GC Sign Puzzle Fail Chest': 'adult'}


# Areas only adult Link enters: their checks are on the adult maps alone (a child sees the area's
# banner and links grey: nothing there for him).
ADULT_ZONES = ('GerudoTrainingGround', 'InsideGanonCastle')


def logic_ages(rows, ages):
    """The rows whose places are on maps both ages share (a dungeon, Hyrule Castle…) marked with
    the ages the logic lets get them (``ages``: {check id: set}): the age switch shows a dungeon's
    adult-only checks to the adult alone. A place with its own age is left as it is; one age
    only, two ages are the default."""
    if not ages:
        return rows
    result = []
    for row in rows:
        found = ages.get(row.get('id'))
        if found and len(found) == 1 and row.get('places'):
            age = next(iter(found))
            places = [dict(p, age=age) if age_of(p.get('map', '')) is None and not p.get('age') else p
                      for p in row['places']]
            row = dict(row, places=places)
        result.append(row)
    return result


def fixed_ages(rows):
    """The rows with the places of :data:`CHECK_AGES` checks (and of ADULT_ZONES) set to that age."""
    result = []
    for row in rows:
        age = CHECK_AGES.get(row.get('name')) or ('adult' if row.get('zone') in ADULT_ZONES else None)
        if age and row.get('places'):
            mine = [p for p in row['places'] if (p.get('age') or age_of(p.get('map', ''))) == age]
            row = dict(row, places=mine or [dict(p, age=age) for p in row['places']])
        result.append(row)
    return result


# Checks the remake has twice, one copy on each age's map with its own save flag (a rock, a pot,
# a hive…): they keep their "(child)" / "(adult)" so the two locations read apart (Ryan, 01/12).
_DOUBLED = set()


def remember_doubled(rows):
    """Note the seed's checks that come as a child copy and an adult copy (same area, same name
    but for the age); shown_name keeps their age."""
    found = {}
    for row in rows or ():
        name = row.get('name') or ''
        match = AGE_SUFFIX.search(name)
        if match:
            found.setdefault((row.get('zone'), AGE_SUFFIX.sub('', name)), set()).add(match.group(0).strip())
    _DOUBLED.clear()
    _DOUBLED.update(base for (_, base), ages in found.items() if len(ages) > 1)


def shown_name(name):
    """A check's name as shown: without "(child)"/"(adult)" (the age switch says whose checks
    are shown) unless the check has a copy for the other age, in the remake's words ("Wasteland
    Chest" -> "Mirage Desert Chest"). The full name stays the check's key (pins, twins…)."""
    name = name or ''
    if AGE_SUFFIX.sub('', name) not in _DOUBLED:
        name = AGE_SUFFIX.sub('', name)
    name = SHOWN_NAMES.get(name, name)
    for old, new in SHOWN_WORDS:
        name = re.sub(old, new, name)
    for old, new in SHOWN_PREFIXES:
        if name.startswith(old):
            return new + name[len(old):]
    return name


def shown_region(region):
    """An area's name as shown (Haunted Wasteland -> Mirage Desert, Dodongo Cavern)."""
    region = SHOWN_REGIONS.get(region, region)
    for old, new in SHOWN_WORDS:
        region = re.sub(old, new, region) if isinstance(region, str) else region
    return region


# Areas the remake keeps in another area's layouts, though the pause screen gives them a map of
# their own (same coordinates): (layout area, own area, name prefix of its checks, its name).
SUB_AREAS = (('HyruleField', 'LakeHylia', ('LH ', 'LH_'), 'Lake Hylia'),
             ('HyruleField', 'LonLonRanch', ('LLR ', 'LLR_'), 'Lon Lon Ranch'))   # same coordinates as the field


def sub_area_places(rows):
    """The rows with the places of an area kept in another's layouts moved to its own maps: Lake
    Hylia's checks (zone LakeHylia, or named "LH …") from HyruleField_Child/Adult to
    LakeHylia_Child/Adult. Rows are copied, never changed."""
    result = []
    for row in rows:
        for layout, own, prefix, label in SUB_AREAS:
            if row.get('zone') != own and not str(row.get('name', '')).startswith(tuple(prefix)):
                continue
            places = row.get('places') or ()
            if any(p.get('area') == layout for p in places):
                row = dict(row, region=label, places=[dict(p, map=p['map'].replace(layout, own, 1), area=own)
                                                      if p.get('area') == layout else p for p in places])
        result.append(row)
    return result


# Checks the logic files under a neighbouring area but the remake's name puts in another: the
# Saria gift at the Kokiri Forest exit (logic: "LW Gift from Saria") is "KF Hyrule Exit…".
NAME_ZONES = (('KF ', 'LostWood', 'KokiriForest', 'Kokiri Forest'),)


# Areas the game gives no map, listed with an area that has one (their own coordinates fit no
# map there, so their checks go to "Not on the map" until placed by hand):
# (area, listed with, its name).
MERGED_AREAS = (('InsideGanonCastle', 'GanonCastle', "Ganondorf's Castle"),
                ('GerudoTrainingGround', 'GerudoFortress', 'Gerudo Fortress'))


def merged_areas(rows, keep=()):
    """The rows of MERGED_AREAS moved to the area they are listed with, without their places;
    areas in ``keep`` (they have a picture after all: a map pack's or a placeholder) stay.
    Rows are copied, never changed."""
    into = {area: (target, name) for area, target, name in MERGED_AREAS if area not in keep}
    result = []
    for row in rows:
        zone = row.get('zone')
        if zone not in into and any(p.get('area') in into for p in row.get('places') or ()):
            zone = next(p['area'] for p in row['places'] if p.get('area') in into)
        if zone in into:
            target, name = into[zone]
            row = dict(row, zone=target, region=name, places=[])
        result.append(row)
    return result


# Checks the game gives no place, at the place of their other-age twin (the same NPC, the other
# age's map): (check, the check whose place it takes, its age).
SHARED_PLACES = (('GC Rolling Goron as Adult', 'GC Rolling Goron as Child', 'adult'),
                 ('GC Rolling Goron as Child', 'GC Rolling Goron as Adult', 'child'))


def shared_places(rows):
    """Rows of SHARED_PLACES with no place given their twin's places on their own age's map.
    Rows are copied, never changed."""
    by_name = {row.get('name'): row for row in rows}
    result = []
    for row in rows:
        for name, source, age in SHARED_PLACES:
            twin = by_name.get(source)
            if row.get('name') == name and not row.get('places') and twin and twin.get('places'):
                other = 'Child' if age == 'adult' else 'Adult'
                places = [{**{k: v for k, v in p.items() if k != 'added'},
                           'map': re.sub(rf'_{other}\b', '_' + age.capitalize(), p.get('map', '')), 'age': age}
                          for p in twin['places']]
                if places:
                    row = dict(row, places=places)
                break
        result.append(row)
    return result


# Areas with no map of their own, drawn inside another area's (its checks are listed there to be
# placed): the Temple of Time stands in Hyrule Castle Town.
ZONE_HOMES = {'TempleOfTime': 'Market'}


def home_area(zone):
    return ZONE_HOMES.get(zone, zone)


def named_zones(rows):
    """The rows with no place in the game listed under the area their name says (NAME_ZONES).
    Rows are copied, never changed."""
    result = []
    for row in rows:
        name = row.get('name') or ''
        for prefix, zone, into, region in NAME_ZONES:
            if not row.get('places') and row.get('zone') == zone and name.startswith(prefix):
                row = dict(row, zone=into, region=region)
                break
        result.append(row)
    return result


def own_places(rows):
    """The rows with each check kept on its own area's maps: a check found in two areas' layouts
    (the Lost Woods bridge chest is in Kokiri Forest's too) keeps only the places of its zone,
    when it has any there. Rows are copied, never changed."""
    result = []
    for row in rows:
        places = row.get('places') or ()
        areas = {p.get('area') for p in places}
        if len(areas) > 1 and row.get('zone') in areas:
            row = dict(row, places=[p for p in places if p.get('area') == row['zone']])
        result.append(row)
    return result


def boss_places(rows):
    """The rows with each boss's reward (``boss#…``, given by the defeat itself: no actor, no
    place) placed where its dungeon's heart container is, in the same boss room. Rows are
    copied, never changed."""
    hearts = {}
    for row in rows:
        if row.get('category') == 'full_bossheart' and row.get('places'):
            hearts.setdefault(row.get('zone'), row['places'])
    if not hearts:
        return rows
    return [dict(row, places=[dict(p) for p in hearts[row.get('zone')]])
            if str(row.get('id', '')).startswith('boss#') and not row.get('places') and row.get('zone') in hearts
            else row for row in rows]


def boss_follow(rows, pinned):
    """After the team's pins: each boss's reward stays where its dungeon's heart container is
    shown (moved or put on another floor in the pin editor), unless the reward has a pin of its
    own (``pinned(row)``). Rows are copied, never changed."""
    hearts = {}
    for row in rows:
        if row.get('category') == 'full_bossheart' and row.get('places'):
            hearts.setdefault(row.get('zone'), row['places'])
    return [dict(row, places=[dict(p) for p in hearts[row.get('zone')]])
            if str(row.get('id', '')).startswith('boss#') and row.get('zone') in hearts and not pinned(row)
            else row for row in rows]


def row_ages(row):
    """The ages a check can be got at, from its places in the game (a place on a child or adult
    map; a map both ages share counts for both) or its name's "(child)"/"(adult)". Places put by
    hand and checks with no place count for both, unless the name says."""
    found = set()
    for place in row.get('places') or ():
        if place.get('added') and place.get('age') not in ('child', 'adult'):
            continue                     # placed by hand: both ages, unless the pin says one
        age = place.get('age') if 'age' in place else age_of(place.get('map', ''))
        found |= {age} if age in ('child', 'adult') else {'child', 'adult'}
    if not found:
        name = row.get('name') or ''
        found = {'child'} if name.endswith('(child)') else {'adult'} if name.endswith('(adult)') else {'child', 'adult'}
    return found


def map_label(map_name, region='', ages=True):
    """'KokiriForest_Child' -> 'Kokiri Forest (child)'; a dungeon keeps its region's name."""
    base, _, rest = map_name.partition('_')
    tags = [t.lower() for t in rest.split('_') if t]
    title = shown_region(region or _words(base))
    extra = [t for t in tags if t in ('child', 'adult') and ages]
    if 'alternative' in tags:
        extra.append('alt.')
    return title + (f' ({", ".join(extra)})' if extra else '')


def map_list(rows, show_filler=False, ages=True):
    """[(map name, label, number of checks)] for every map with at least one check, in game order
    (rows come sorted by zone)."""
    order, regions, numbers = [], defaultdict(lambda: defaultdict(int)), defaultdict(int)
    for row in rows:
        if is_filler_only(row) and not show_filler:
            continue
        for place in row.get('places') or ():
            name = place.get('map')
            if not name:
                continue
            if name not in numbers:
                order.append(name)
            numbers[name] += 1
            regions[name][row.get('region') or ''] += 1
    result = []
    for name in order:
        region = max(regions[name].items(), key=lambda kv: kv[1])[0]
        result.append((name, map_label(name, region, ages), numbers[name], region))
    # Areas in game order; within one area, child before adult before alternatives.
    first = {}
    for _, _, _, region in result:
        first.setdefault(region, len(first))
    age = (lambda name: 2 if 'Alternative' in name else 1 if '_Adult' in name else 0)
    result.sort(key=lambda item: (first[item[3]], age(item[0])))
    return [(name, label, count) for name, label, count, _ in result]


# ---- from metres to pixels --------------------------------------------------------------------

@dataclass
class View:
    """Top-down view of one map: world (x, z) -> canvas pixels, with zoom and pan.

    Without a map image the view frames the checks themselves (their bounds plus a margin). With
    an image, ``calibration`` = (x0, z0, metres per pixel) of the image's top-left corner.
    """
    width: int
    height: int
    bounds: tuple                    # (min x, min z, max x, max z) in metres
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0
    margin: int = 28

    @classmethod
    def around(cls, found, width, height):
        xs = [m.x for m in found] or [0.0]
        zs = [m.z for m in found] or [0.0]
        pad = 3.0
        return cls(width, height, (min(xs) - pad, min(zs) - pad, max(xs) + pad, max(zs) + pad))

    @property
    def scale(self):
        """Pixels per metre at zoom 1: the whole map fits, same scale on both axes."""
        w = max(self.bounds[2] - self.bounds[0], 1.0)
        h = max(self.bounds[3] - self.bounds[1], 1.0)
        return min((self.width - 2 * self.margin) / w, (self.height - 2 * self.margin) / h) * self.zoom

    def to_screen(self, x, z):
        cx = (self.bounds[0] + self.bounds[2]) / 2
        cz = (self.bounds[1] + self.bounds[3]) / 2
        return (self.width / 2 + (x - cx) * self.scale + self.pan_x,
                self.height / 2 + (z - cz) * self.scale + self.pan_y)

    def to_world(self, px, py):
        cx = (self.bounds[0] + self.bounds[2]) / 2
        cz = (self.bounds[1] + self.bounds[3]) / 2
        return (cx + (px - self.width / 2 - self.pan_x) / self.scale,
                cz + (py - self.height / 2 - self.pan_y) / self.scale)

    def zoom_at(self, px, py, factor, lowest=0.5, highest=12.0):
        """Zoom by ``factor`` keeping the world point under (px, py) in place."""
        x, z = self.to_world(px, py)
        self.zoom = min(max(self.zoom * factor, lowest), highest)
        sx, sy = self.to_screen(x, z)
        self.pan_x += px - sx
        self.pan_y += py - sy

    def resize(self, width, height):
        self.width, self.height = width, height


def hit(found, view, px, py, size):
    """The marker under the pointer (the topmost: last drawn), or None."""
    half = size / 2 + 2
    for marker in reversed(found):
        sx, sy = view.to_screen(marker.x, marker.z)
        if abs(px - sx) <= half and abs(py - sy) <= half:
            return marker
    return None


def draw_order(found):
    """Draw cleared markers first and the actionable ones on top."""
    rank = {'cleared': 0, 'blocked': 1, 'unknown': 2, 'inspectable': 3, 'partial': 4, 'available': 5}
    return sorted(found, key=lambda m: rank[m.status])
