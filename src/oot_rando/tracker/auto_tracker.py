"""Save-driven tracker: observed collection, inventory and spoiler-safe availability."""
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import threading

from oot_rando.logic.rules import split_age_member
from oot_rando.randomizer.artifact import read_artifact
from oot_rando.tracker.manual_tracker import ManualTracker
from oot_rando.formats.save_file import load_snapshot
from oot_rando.paths import state_dir
from oot_rando.pc_port import KNOWN_EXES, port_exe
from oot_rando.game.remake_world import ZONE_LABELS
from oot_rando.patching.key_adapter import dungeon_keys
from oot_rando.patching.soul_adapter import soul_name


NAND_SAVE = ('nand', 'user', 'save')


def emulator_save_root(path):
    """NAND save folder of a portable emulator whose mods folder holds ``path``, or None.

    Portable yuzu-family emulators (Ryuchii, Eden...) keep ``load/<title>`` (mods) and
    ``nand/user/save`` side by side in their ``user`` folder."""
    for folder in (Path(path), *Path(path).parents):
        if folder.name.lower() == 'load' and (folder.parent / 'nand').is_dir():
            return folder.parent.joinpath(*NAND_SAVE)
    return None


def port_appdata_names(root):
    """Names of the %APPDATA% folders a PC port may keep its saves in: its exe's, then the known ports'.

    Both spellings are kept (``longshot`` from the exe, ``Longshot`` as the port writes it): they
    are one folder on Windows (find_save_slots merges them) but two on case-sensitive systems."""
    exe = port_exe(root) if root.is_dir() else None
    names = [port_save_name(exe.stem)] if exe else []
    for known in KNOWN_EXES:
        name = port_save_name(Path(known).stem).capitalize()
        if name not in names:
            names.append(name)
    return names


def port_save_name(stem):
    """The save folder name of a port exe: Longshot 4.x's game (``longshot-game``) saves as ``Longshot``."""
    return stem[:-len('-game')] if stem.lower().endswith('-game') else stem


LONGSHOT4_PROFILES = ('Longshot', 'data', 'profiles')   # below %LOCALAPPDATA%


def longshot4_save_roots():
    """Save folders of Longshot 4.x: ``%LOCALAPPDATA%/Longshot/data/profiles/<profile>/saves``,
    one per profile (``default`` unless the player made others). Empty off Windows or without 4.x."""
    local = os.environ.get('LOCALAPPDATA')
    if not local:
        return []
    profiles = Path(local).joinpath(*LONGSHOT4_PROFILES)
    try:
        folders = sorted(p for p in profiles.iterdir() if p.is_dir())
    except OSError:
        return []
    return [folder / 'saves' for folder in folders]


def linux_data_home():
    """``$XDG_DATA_HOME``, else ``~/.local/share`` (None on Windows)."""
    if os.name == 'nt':
        return None
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')


def save_roots(hookshot_root=None, mods=None):
    """Save folders of a PC port (``<game>/user/save``, or ``%APPDATA%/<Port>/save`` where Longshot
    moves them on import, renaming the old folder ``save.moved-<date>``; Longshot's Linux build:
    ``~/.local/share/longshot/save``), of a portable emulator holding ``mods`` (its mods folder or
    a seed in it), of Longshot 4.x's profiles (always: they don't depend on the game folder), and
    of Eden in %APPDATA% (NAND user saves)."""
    from oot_rando.longshot_v4 import profile_for_save_discovery
    if profile := profile_for_save_discovery(mods or hookshot_root):
        return [profile / 'saves']
    roots = []
    appdata = os.environ.get('APPDATA')
    if hookshot_root:
        root = Path(hookshot_root)
        if root.name.lower() == 'mods':
            root = root.parent
        roots.append(root / 'user' / 'save')
        if appdata:
            roots.extend(Path(appdata) / name / 'save' for name in port_appdata_names(root))
        data = linux_data_home()
        if data:
            names = dict.fromkeys(name.lower() for name in port_appdata_names(root))
            roots.extend(data / name / 'save' for name in names)

    portable = emulator_save_root(mods) if mods else None
    if portable:
        roots.append(portable)
    roots.extend(longshot4_save_roots())   # 4.x keeps its saves in a profile, whatever the game folder
    if appdata:
        roots.append(Path(appdata) / 'eden' / 'nand' / 'user' / 'save')
    unique = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def find_save_slots(hookshot_root=None, title=None, mods=None):
    """Every slot_*/progress.sav below the known save folders (any depth)."""
    found = {}
    for save in save_roots(hookshot_root, mods):
        if not save.is_dir():
            continue
        # The emulator NAND holds every game: keep this title's folders only.
        emulator = tuple(part.lower() for part in save.parts[-3:]) == NAND_SAVE
        for path in save.rglob('progress.sav'):
            if not path.parent.name.startswith('slot_'):
                continue
            if emulator and title and title.upper() not in (part.upper() for part in path.parts):
                continue
            found.setdefault(path.resolve(), path)   # one entry when two roots reach the same save
    return sorted(found.values())


# Logic items bought in shops, and the inventory items of the save that prove Link has them.
STAND_INS = ((('Buy Deku Nut (5)', 'Buy Deku Nut (10)'), ('Deku Nuts (5)', 'Deku Nuts (10)', 'Deku Nut Capacity')),
             (('Buy Deku Stick (1)',), ('Deku Stick (1)', 'Deku Stick Capacity')),
             (('Buy Deku Shield',), ('Deku Shield',)))


def newest_save(hookshot_root=None, title=None, mods=None):
    """The progress.sav written most recently across every save and slot."""
    best, best_time = None, None
    for path in find_save_slots(hookshot_root, title, mods):
        try:
            written = path.stat().st_mtime
        except OSError:
            continue
        if best_time is None or written > best_time:
            best, best_time = path, written
    return best


def default_port_save_roots():
    """Standard OS save folders for known PC ports when no port root is specified."""
    roots = []
    appdata = os.environ.get('APPDATA')
    names = port_appdata_names(Path("."))
    if appdata:
        roots.extend(Path(appdata) / name / 'save' for name in names)
    data = linux_data_home()
    if data:
        for name in dict.fromkeys(n.lower() for n in names):
            roots.append(data / name / 'save')
    roots.extend(longshot4_save_roots())
    return roots

def resolve_party_save_root(recorded_saves, mods=None, fallback_saves=None):
    """Resolve a party save folder across PCs, usernames, and moved/extracted builds."""
    from oot_rando.longshot_v4 import profile_for_save_discovery
    profile = profile_for_save_discovery(mods)
    candidates = []
    if recorded_saves:
        rec = Path(recorded_saves)
        candidates.append(rec)
        if rec.name and not rec.name.startswith("slot_"):
            for root in save_roots(mods, mods):
                if root.is_dir():
                    account_cand = root / rec.name
                    if account_cand.is_dir() and any(account_cand.glob("slot_*/progress.sav")):
                        candidates.append(account_cand)
    search_roots = [profile / 'saves' / 'save'] if profile else list(save_roots(mods, mods))
    if profile is None:
        for r in default_port_save_roots():
            if r not in search_roots:
                search_roots.append(r)
    for root in search_roots:
        if not root.is_dir():
            continue
        if any(root.glob("slot_*/progress.sav")):
            candidates.append(root)
        try:
            for child in sorted(root.iterdir()):
                if child.is_dir() and any(child.glob("slot_*/progress.sav")):
                    candidates.append(child)
        except OSError:
            pass
    if fallback_saves:
        candidates.append(Path(fallback_saves))
    if profile is not None:
        root = (profile / 'saves').resolve()
        candidates = [candidate for candidate in candidates if candidate.resolve().is_relative_to(root)]
    for cand in candidates:
        if cand.is_dir() and any(cand.rglob("progress.sav")):
            return cand
    for cand in candidates:
        if cand.is_dir():
            return cand
    if profile is not None:
        return profile / 'saves' / 'save'
    return Path(recorded_saves) if recorded_saves else Path(fallback_saves or ".")


def soul_zones(metadata, counts):
    """Souls of a seed by zone: ``[(zone label, [(soul name, owned)])]``, in map order.

    A family soul is listed in every zone where its enemies appear. Seeds tracked
    before the zones were recorded show their souls under a single group.
    """
    metadata = metadata or {}
    souls = metadata.get('souls')
    if souls is None:
        tracked = sorted({rule['item'] for rule in metadata.get('inventory', []) if rule['item'].startswith('Soul (')})
        souls = [{'item': item, 'zones': ['All zones']} for item in tracked]
    order = list(ZONE_LABELS)
    zones = {}
    for soul in souls:
        for zone in soul['zones'] or ['Other']:
            zones.setdefault(zone, []).append((soul_name(soul['item'], False), bool(counts.get(soul['item']))))
    return [(ZONE_LABELS.get(zone, zone), sorted(entries))
            for zone, entries in sorted(zones.items(), key=lambda z: (order.index(z[0]) if z[0] in order else -1, z[0]))]


ADULT_GEAR = ('Master', 'Biggoron', 'Giant', 'Mirror')     # only adult Link holds these
CHILD_GEAR = ('Kokiri', 'Deku')                            # only young Link holds these


def played_age(snapshot):
    """Link's age in a save or in the live game: the game's ``Sequence_IsChildhood`` flag, else
    the sword and shield he holds (PlayerStatus.EquipWeapon / EquipShield) or, failing those,
    the ones kept for the other age (AnotherEraEquip…).
    'child', 'adult' or None (the save does not tell)."""
    from oot_rando.catalog.hashing import murmur3
    childhood = ((snapshot or {}).get('bool') or {}).get(murmur3('Sequence_IsChildhood'))
    if childhood is not None:                 # the game's own flag: live from memory, or saved
        return 'child' if childhood else 'adult'
    strings = (snapshot or {}).get('strings') or {}

    def age_of(*names):
        for name in names:
            value = strings.get(murmur3(name)) or ''
            if any(word in value for word in ADULT_GEAR):
                return 'adult'
            if any(word in value for word in CHILD_GEAR):
                return 'child'
        return None
    held = age_of('PlayerStatus.EquipWeapon', 'PlayerStatus.EquipShield')
    if held:
        return held
    other = age_of('PlayerStatus.AnotherEraEquipWeapon', 'PlayerStatus.AnotherEraEquipShield')
    return {'adult': 'child', 'child': 'adult'}.get(other)


def played_map(snapshot):
    """The map Link is on in a save (``Sequence_CurrentBanc``: "KokiriForest_Child",
    "InsideTheDekuTree"…), its folder and file suffixes taken off; None if the save does not say."""
    import re
    from oot_rando.catalog.hashing import murmur3
    value = ((snapshot or {}).get('strings') or {}).get(murmur3('Sequence_CurrentBanc')) or ''
    name = re.sub(r'(?:_(?:Static|Dynamic))?(?:\..*)?$', '', value.replace('\\', '/').rsplit('/', 1)[-1])
    return name or None


def _apply_dungeon_keys(counts, known, metadata, snapshot, observed_checks=None):
    from oot_rando.patching.key_adapter import FOLDER_DUNGEON, RING_DUNGEONS, dungeon_keys
    apos = chr(39)
    ring_totals = {FOLDER_DUNGEON[f].replace(apos, ''): n for f, n in RING_DUNGEONS.items()}
    for dungeon, small, boss in dungeon_keys((metadata or {}).get('keys'), snapshot):
        norm = dungeon.replace(apos, '')
        if small is not None:
            sk = f'Small Key ({norm})'
            known.add(sk)
            counts[sk] = max(int(counts.get(sk, 0)), int(small[0]))
        if boss is not None:
            bk = f'Boss Key ({norm})'
            known.add(bk)
            if boss:
                counts[bk] = max(int(counts.get(bk, 0)), 1)
    for item_name, amt in (observed_checks or {}).items():
        if item_name.startswith('Small Key Ring (') and item_name.endswith(')'):
            norm = item_name[len('Small Key Ring ('):-1].replace(apos, '')
            counts[item_name] = max(int(counts.get(item_name, 0)), int(amt))
            sk = f'Small Key ({norm})'
            known.add(sk)
            counts[sk] = max(int(counts.get(sk, 0)), ring_totals.get(norm, int(amt)))


class TrackerSession:
    """A session observes one selected save; rollbacks replace its automatic state."""
    def __init__(self, directory, slot, save_path='', live=None, manual_directory=None):
        self.directory = Path(directory)
        self.live, self.live_status = live, ''   # live_memory.LiveGameData, optional
        self.live_bool64 = False
        self.manifest, catalogue = read_artifact(directory)
        self.seed_id, self.slot = self.manifest['seed_id'], slot
        self.checks = catalogue['checks']
        self.save_path = str(save_path)
        self.manual = ManualTracker(manual_directory if manual_directory is not None else state_dir() / 'tracker',
                                    self.seed_id, slot, [c['id'] for c in self.checks])
        self.metadata = None
        if self.manifest.get('tracking'):
            self.metadata = json.loads((self.directory / 'tracking.json').read_text(encoding='utf-8'))
            self.metadata['_known64'] = set(self.metadata.get('known_bool64', []))
        self._lock = threading.RLock()
        self._automatic, self._access = set(), {}
        self._soul_reasons = {}
        self.twins = {}                  # remake check id -> its logic row's id (tracker/check_twins)
        self.game_age = None             # 'child' or 'adult' in the latest save read, None until known
        self.game_map = None             # the map Link is on in the latest save read (Sequence_CurrentBanc)
        self._inventory = (Counter(), set())
        from oot_rando.tracker.dpad_state import default_dpad_state
        self._dpad = default_dpad_state()
        self._keys = dungeon_keys((self.metadata or {}).get('keys'), None)   # 0 found until a save is read
        self._fingerprint = None
        self._logic, self._logic_error, self._fixed, self._earned = None, '', {}, frozenset()
        self._observed, self._goal = False, False
        self._link = 'none'   # see ``link``
        # A rupee or heart kept for later (full wallet or hearts) checks its row off anyway.
        self._check_off_saved = True
        self._source_path = ''
        self._good_summary = None
        self._summary = {'status': 'Choose a save to enable automatic tracking.',
                         'updated_at': '', 'automatic': 0, 'available': 0, 'blocked': 0,
                         'unknown': len(self.checks)}

    @property
    def check_off_saved(self):
        return self._check_off_saved

    @check_off_saved.setter
    def check_off_saved(self, value):
        with self._lock:
            self._check_off_saved = bool(value)
            self._fingerprint = None             # read the save again

    def _row_collected(self, row, snapshot):
        """A row's own flag, or (check off saved) the flag of its minor reward having dropped."""
        if row.get('collection') and self._collected(row['collection'], snapshot, self.metadata) is True:
            return True
        return bool(self._check_off_saved and row.get('seen')
                    and self._collected(row['seen'], snapshot, self.metadata) is True)

    @property
    def link(self):
        """How the save relates to the seed at the latest read: 'linked' (a save of this seed),
        'other' (a save of another seed or of the vanilla game) or 'none' (no save read yet)."""
        with self._lock:
            return self._link

    @property
    def goal_reached(self):
        """Archipelago goal flag seen true (save or running game) for this save."""
        with self._lock:
            return self._goal

    @property
    def completed(self):
        with self._lock:
            return self._automatic | self.manual.completed

    def set_completed(self, ident, value):
        with self._lock:
            self.manual.set_completed(ident, value)

    def set_note(self, ident, item):
        """Note the item seen at a check (map tracker); empty text clears it."""
        with self._lock:
            self.manual.set_note(ident, item)

    def dpad_state(self):
        """Latest live D-pad equipment & trade-cycle state."""
        with self._lock:
            return dict(self._dpad)

    def notes(self):
        with self._lock:
            return dict(self.manual.notes)

    def check_state(self, ident):
        with self._lock:
            automatic = ident in self._automatic
            completed = automatic or ident in self.manual.completed
            row = (self.metadata or {}).get('checks', {}).get(ident, {})
            # A manually checked row is not evidence that the planned reward was obtained.
            reward = row.get('reward', '') if automatic else ''
            # No saved flag to read (an NPC gift, a shop refill, a source left in place
            # that keeps no flag): only a manual tick completes the row.
            untracked = self.metadata is not None and not row.get('collection')
            access = self._access.get(ident, 'unknown')
            if ident in self.twins:                  # the logic row of the same place decides
                access = self._access.get(self.twins[ident], access)
            return {'completed': completed, 'access': access,
                    'reward': reward, 'source': 'save' if automatic else (
                        'manual' if completed else ''), 'observed': automatic,
                    'untracked': untracked, 'missing_souls': tuple(self._soul_reasons.get(ident, ()))}

    def add_collections(self, refs):
        """Save flags found after the seed was made ({check id: {'type', 'hash'}}), for checks
        that had none (Gold Skulltulas named in the Map Tracker's pin editor)."""
        with self._lock:
            rows = (self.metadata or {}).get('checks', {})
            for ident, ref in refs.items():
                if ident in rows and not rows[ident].get('collection'):
                    rows[ident]['collection'] = ref
            self._fingerprint = None             # read the save again with them

    def _get_logic(self):
        if self._logic is not None or self._logic_error:
            return self._logic
        graph = self.metadata.get('logic')
        if not graph:
            return None
        try:
            from oot_rando.logic.rules import Logic
            from oot_rando.logic.world import World
            data = World()
            if data.fingerprint() != self.metadata.get('logic_world_sha256'):
                raise ValueError('Seed generated with another logic version: regenerate it '
                                 'to filter accessibility.')
            exits = {(a, b): set(items) for a, b, items in graph['exits']}
            self._logic = Logic(data, graph['settings'], exits, graph['locations'])
            self._logic.virtual = graph['virtual']
            self._fixed = self.fixed_items(data, self._logic)
            self._earned = self.earned_items(data, self._fixed)
        except (OSError, ValueError, KeyError, ImportError) as error:
            self._logic_error = str(error)
        return self._logic

    def logic_ages(self):
        """{check id: {'child', 'adult'}}: the ages the logic lets get each check, with every item
        (one sweep, kept for the seed). The map uses it for checks on maps both ages share (a
        dungeon): the age switch then shows a check only for the ages that can get it. Remake
        events count by their own rule; souls never decide an age. {} without logic."""
        cached = getattr(self, '_logic_ages', None)
        if cached is not None:
            return cached
        result = {}
        logic = self._get_logic()
        if logic is not None:
            try:
                result = self._compute_logic_ages(logic)
            except Exception:                       # noqa: BLE001 - no ages: the map shows both
                result = {}
        self._logic_ages = result
        return result

    def _compute_logic_ages(self, logic):
        from oot_rando.logic.rules import age_member
        graph = (self.metadata or {}).get('logic') or {}
        souls = ({item for _, _, items in graph.get('exits', ()) for item in items}
                 | {item for items in (graph.get('locations') or {}).values() for item in items}
                 | {item for members in logic.virtual.values() for m in members if m.startswith('Souls|')
                    for item in m.split('|')[1:]})
        everything = {item: 9 for item in set(logic.data.item_table) | set(logic.referenced) | souls}
        everything['Gold Skulltula Token'] = 100
        placements = {location: None for location in logic.location_names()}
        placements.update({location: None for location in logic.virtual})
        placements.update(self._fixed or {})
        state, _, _ = logic.sweep(placements, logic.new_state(everything))
        events = {}
        for region_name, region in logic.regions.items():
            for event, rule in region['events']:
                for age in ('child', 'adult'):
                    if region_name in state.reached[age] and rule(state, state.counts, age):
                        events.setdefault(event, set()).add(age)

        def member_ok(member, age):
            if member.startswith('Souls|'):
                return True
            only, location = split_age_member(member)
            return (not only or only == age) and logic.accessible(state, age_member(age, location))
        result = {}
        for gid, row in (self.metadata or {}).get('checks', {}).items():
            location = self.logic_location(gid, row)
            if not location:
                continue
            members = logic.virtual.get(location)
            if members is None:
                ages = {age for age in ('child', 'adult') if logic.accessible(state, age_member(age, location))}
            else:
                others = [m for m in members if not m.startswith('Souls|')]
                if not others:                       # a remake event: its own rule's ages
                    named = [m.split('|', 1)[1] for m in members if not m.startswith('Souls|Soul (')]
                    if not named:
                        continue
                    ages = set.intersection(*(events.get(name, set()) for name in named))
                elif row.get('logic') in ('area', 'group'):
                    aged = [m for m in others if split_age_member(m)[0]] or others
                    ages = {age for age in ('child', 'adult') if any(member_ok(m, age) for m in aged)}
                else:
                    ages = {age for age in ('child', 'adult') if all(member_ok(m, age) for m in others)}
            if ages:
                result[gid] = ages
        return result

    def inventory(self):
        """Observed inventory: ({item: level}, items readable in the save, items the seed tracks)."""
        with self._lock:
            counts, known = self._inventory
            tracked = {rule['item'] for rule in (self.metadata or {}).get('inventory', [])}
            return dict(counts), set(known), tracked

    def keys(self):
        """``[(dungeon, (found, total) or None, boss key or None)]`` at the latest read."""
        with self._lock:
            return list(self._keys)

    def souls(self):
        """Souls of the seed by zone, with whether each one is owned (see :func:`soul_zones`)."""
        counts, _, _ = self.inventory()
        return soul_zones(self.metadata, counts)

    @staticmethod
    def observed_inventory(snapshot, metadata):
        counts, known = Counter(), set()
        for rule in metadata.get('inventory', []):
            key, item = int(rule['hash']), rule['item']
            if key in snapshot['bool']:
                known.add(item)
                if snapshot['bool'][key]:
                    counts[item] = max(counts[item], rule.get('count', 1))
            elif snapshot['bool'] and item.startswith('Soul ('):
                known.add(item)         # a save read without the soul's flag: not found yet (01/12)
        return counts, known

    # Locations whose item never moves with these settings, given to the logic as the N64
    # randomizer does: the shops' own wares, enemy drops (Deku Sticks, Nuts…) and the story
    # events (the Master Sword pedestal's "Time Travel", Ruto's letter delivered to King Zora,
    # Pierre's Scarecrow Song, the Bombchu Bowling bombchus). Left empty, the logic can never
    # prove a shield bought, a stick from a Deku Baba, adult Link or the way past King Zora, and
    # every check behind them shows "logic unknown".
    FIXED_TYPES = ('Shop', 'Drop', 'Event')
    # The bean salesman is never shuffled: reached as child, the logic has the beans (Ryan, 07/12).
    FIXED_LOCATIONS = ('Master Sword Pedestal', 'ZR Magic Bean Salesman')
    # Beans the logic may also name but no seed places (beans are not shuffled): with the
    # salesman fixed they are never assumed, so a bean spot is red until he is reachable.
    UNPLACED_BEANS = ('Magic Bean', 'Magic Bean Pack')

    @classmethod
    def fixed_items(cls, data, logic):
        """{location: vanilla item} for those locations, leaving out every one that a check of
        this seed stands for (a shuffled shop shelf, say): only items the seed did not move."""
        shuffled = {name for names in (logic.virtual or {}).values() for name in names}
        fixed = {}
        for location in logic.location_names():
            if location in shuffled:
                continue
            if data.location_type(location) in cls.FIXED_TYPES or location in cls.FIXED_LOCATIONS:
                item = data.vanilla_item(location)
                if item:
                    fixed[location] = item
        from oot_rando.logic.rando_options import GANON_KEY_GOALS
        if (logic.settings or {}).get('shuffle_ganon_bosskey') in GANON_KEY_GOALS:
            # Ganon's Boss Key given on its goal: the logic gets it there (full_randomizer).
            fixed['Gift from Sages'] = 'Boss Key (Ganons Castle)'
        return fixed

    @staticmethod
    def saved_counts(snapshot, metadata, referenced, counts, known):
        """Keys and tokens as the save counts them, as exact amounts: the logic then knows that
        a check needing one more key or token is blocked (red), not "logic unknown" (yellow).
        Small keys = found in the dungeon (DungeonInfo.<dungeon>.SmallKeyTotalNum, or all with
        a key ring or keys removed), boss key = IsGetBossKey, tokens = their pouch count. Only
        what the save really holds is counted; the rest stays unknown."""
        ints = (snapshot or {}).get('int', {})
        rows = metadata.get('keys') or []
        for row, (dungeon, small, boss) in zip(rows, dungeon_keys(rows, snapshot)):
            name = dungeon.replace("'", '')
            if small and row.get('small') and int(row['small']['found']) in ints:
                item = f'Small Key ({name})'
                if item in referenced:
                    counts[item] = max(counts[item], small[0])
                    known.add(item)
            if boss is not None and row.get('boss') and (row['boss'].get('all') or int(row['boss']['hash']) in (snapshot or {}).get('bool', {})):
                item = f'Boss Key ({name})'
                if item in referenced:
                    counts[item] = max(counts[item], 1 if boss else 0)
                    known.add(item)
        for rule in metadata.get('counters') or ():
            key = int(rule['hash'])
            if key in ints:
                counts[rule['item']] = max(counts[rule['item']], int(ints[key] or 0))
                known.add(rule['item'])
            elif ints:          # a save read, without the number: the game writes it at the first one
                counts[rule['item']] = max(counts[rule['item']], 0)
                known.add(rule['item'])

    @staticmethod
    def stand_ins(counts, known, referenced):
        """Deku Nuts, Deku Sticks and the Deku Shield as the logic names them: bought in a shop
        ("Buy Deku Nut (5)"…). With the shops' shelves shuffled the logic can never prove a
        purchase, so a check that only these open showed "logic unknown". The save's own flags
        say whether Link ever got them: got one, the logic has it; the flags read and none got,
        it has none (the check is blocked, red) unless the logic earns it another way."""
        for buys, held in STAND_INS:
            if not any(b in referenced for b in buys):
                continue
            if any(counts.get(item) for item in held):
                for buy in buys:
                    counts[buy] = max(counts[buy], 1)
                    known.add(buy)
            elif any(item in known for item in held):
                known.update(buys)

    @staticmethod
    def earned_items(data, fixed):
        """What the logic earns by itself as it goes: the story events of its regions ("Showed
        Mido Sword & Shield", "Deku Tree Clear", "Drain Well"…) and the fixed items above. They
        are never assumed as unknowns: the logic proves them from what the player has, so a
        check behind one that is not earned yet shows blocked, not "logic unknown"."""
        events = {name for region in data.regions for name in region.get('events', {})}
        # The remake's own events too (remake.json: "GC Lower Ledge Chests", "DMC Lower Grotto
        # Chest"…): a chest behind one that is not earned yet is blocked (red), not unknown.
        events |= {name for names in (getattr(data, 'remake', {}) or {}).get('events', {}).values() for name in names}
        if 'Buy Magic Bean' in fixed.values():
            events |= set(TrackerSession.UNPLACED_BEANS)
        return frozenset(events | set(fixed.values()))

    def _availability(self, snapshot, metadata):
        self._soul_reasons = {}
        logic = self._get_logic()
        if logic is None:
            return {}
        counts, known = self.observed_inventory(snapshot, metadata)
        # Observed, completed sources can confirm cumulative counts (e.g. keys already spent).
        # They must never add rewards from unchecked locations.
        observed_counts = Counter()
        for gid, row in metadata['checks'].items():
            ref = row.get('collection')
            if ref and self._collected(ref, snapshot, metadata) is True and row.get('item'):
                observed_counts[row['item']] += 1
        for item, amount in observed_counts.items():
            if item.startswith(('Small Key (', 'Small Key Ring (', 'Boss Key (')) or item in (
                    'Gold Skulltula Token', 'Heart Container', 'Piece of Heart'):
                counts[item] = max(counts[item], amount)
        self.saved_counts(snapshot, metadata, logic.referenced, counts, known)
        self.stand_ins(counts, known, logic.referenced)
        _apply_dungeon_keys(counts, known, metadata, snapshot, observed_counts)
        placements = {location: None for location in logic.location_names()}
        placements.update({location: None for location in logic.virtual})
        placements.update(self._fixed)
        state, available, _ = logic.sweep(placements, logic.new_state(dict(counts)))
        # Missing counters/flags are uncertainty, not proof that a check is blocked.
        optimistic = dict(counts)
        for item in logic.referenced - known - self._earned:
            optimistic[item] = max(99, optimistic.get(item, 0))
        best, possible, _ = logic.sweep(placements, logic.new_state(optimistic))
        result = {}
        known_locations = set(placements)
        for gid, row in metadata['checks'].items():
            location = self.logic_location(gid, row)
            if location not in known_locations:
                result[gid] = 'unknown'
            elif location in available:
                result[gid] = 'available'
            elif row.get('logic') == 'area':
                # An area-wide source is proven only when its whole area is. When
                # part of the area is reachable now, the source may be: "partial".
                if self._partly_reachable(logic, state, location):
                    result[gid] = 'partial'
                elif not self._partly_reachable(logic, best, location):
                    result[gid] = 'blocked'
                else:
                    result[gid] = 'unknown'
            elif location not in possible:
                result[gid] = 'blocked'
            else:
                result[gid] = 'unknown'
        self._soul_reasons = self._missing_souls(logic, placements, counts, known, metadata, result)
        return result

    def _missing_souls(self, logic, placements, counts, known, metadata, access):
        """Check id → souls (items) still missing for a check the souls alone would open.

        Only checks reachable with the current inventory plus every missing soul are
        explained; a soul is named when that check stays closed without it. Cached by
        inventory: the result only depends on the counts.
        """
        souls = sorted({s['item'] for s in metadata.get('souls') or []}
                       | {i for i in logic.referenced if i.startswith('Soul (')})
        missing = [s for s in souls if not counts.get(s) and (s in known or not known)]
        if not missing:
            return {}
        key = (tuple(sorted(counts.items())), tuple(missing))
        cached = getattr(self, '_soul_cache', None)
        if cached and cached[0] == key:
            return cached[1]
        candidates = {gid: self.logic_location(gid, metadata['checks'][gid])
                      for gid, value in access.items() if value != 'available'}
        candidates = {gid: loc for gid, loc in candidates.items() if loc in placements}
        reasons = {}
        if candidates:
            def reachable(extra):
                with_souls = Counter(counts)
                with_souls.update({s: 1 for s in extra})
                return logic.sweep(placements, logic.new_state(dict(with_souls)))[1]
            opened = reachable(missing)
            candidates = {gid: loc for gid, loc in candidates.items() if loc in opened}
            for soul in missing if candidates else ():
                still = reachable([s for s in missing if s != soul])
                for gid, loc in candidates.items():
                    if loc not in still:
                        reasons.setdefault(gid, []).append(soul)
        self._soul_cache = (key, reasons)
        return reasons

    @staticmethod
    def _partly_reachable(logic, state, location):
        members = logic.virtual.get(location, [])
        guards = [m for m in members if m.startswith('Souls|')]
        others = [m for m in members if not m.startswith('Souls|')]
        # A source of one age's maps: only the part of the area done at that age counts.
        aged = [m for m in others if split_age_member(m)[0]]
        return (all(logic.accessible(state, g) for g in guards)
                and any(logic.accessible(state, m) for m in aged or others))

    @staticmethod
    def logic_location(gid, row):
        """Logic node answering 'can I do this check?'.

        Remake sources use their virtual location (exact, group or area-wide
        prudent conjunction); untouched AP checks use their AP name directly.
        """
        if gid.startswith('ap#'):
            return gid[3:]
        if row.get('logic') in ('exact', 'group', 'area'):
            return row.get('location')
        return None

    @staticmethod
    def _collected(ref, snapshot, metadata):
        key = int(ref['hash'])
        if ref['type'] == 'bool64':
            if not snapshot.get('bool64_complete') or str(key) not in metadata.get('_known64', metadata.get('known_bool64', [])):
                return None
            return bool(snapshot['bool64'].get(key, False))
        if ref['type'] == 'bool':
            return snapshot['bool'].get(key)
        return None

    def refresh(self):
        """Called off the Tk thread. Invalid reads retain the last good display."""
        path = str(self.save_path).strip()
        if not self.metadata:
            return self._failure('This old seed has no tracking data. Generate a new seed.')
        if not path:
            with self._lock:
                self._link = 'none'
            return self._failure('Choose the progress.sav file of the game to track.')
        try:
            snapshot = load_snapshot(path)
            marker = self.metadata.get('seed_marker')
            if not marker or snapshot['bool'].get(int(marker)) is not True:
                with self._lock:
                    self._link = 'other'
                return self._failure('This save is not linked to this seed. Start a new game with this seed.', reset=True)
            live_digest, self.live_status = None, ''
            if self.live is not None:
                live_digest = self._merge_live(snapshot, int(marker))
            token = (str(Path(path).resolve()), snapshot['sha256'], live_digest)
            if token == self._fingerprint:
                if self._good_summary:
                    self._summary = dict(self._good_summary)
                return dict(self._summary)
            automatic = {gid for gid, row in self.metadata['checks'].items() if self._row_collected(row, snapshot)}
            goal_key = self.metadata.get('goal_marker')
            goal = bool(goal_key) and snapshot['bool'].get(int(goal_key)) is True
            access = self._availability(snapshot, self.metadata)
            inventory = self.observed_inventory(snapshot, self.metadata)
            from oot_rando.patching.key_adapter import dungeon_keys
            keys = dungeon_keys(self.metadata.get('keys'), snapshot)
            stamp = datetime.fromtimestamp(snapshot['mtime_ns'] / 1e9).strftime('%H:%M:%S')
            status = 'Synced with the latest save'
            if live_digest:
                stamp = datetime.now().strftime('%H:%M:%S')
                status = 'Real time (game memory)' + ('' if self.live_bool64 else ' • chests at the latest save')
            elif self.live_status:
                status += ' • real time unavailable: ' + self.live_status
            if self._logic_error:
                status += ' • accessibility unavailable: ' + self._logic_error
            elif not self.metadata.get('logic'):
                status += ' • accessibility not available for this seed'
            from oot_rando.tracker.dpad_state import read_dpad_state
            dpad_info = read_dpad_state(snapshot)
            with self._lock:
                self._automatic, self._access = automatic, access
                self._goal = self._goal or goal
                self._dpad = dpad_info
                self._inventory = inventory
                self._keys = keys
                self.game_age = played_age(snapshot) or self.game_age
                self.game_map = played_map(snapshot) or self.game_map
                self._fingerprint, self._observed, self._source_path = token, True, path
                self._link = 'linked'
                self._summary = {'status': status, 'updated_at': stamp, 'automatic': len(automatic),
                                 'available': sum(v == 'available' for v in access.values()),
                                 'blocked': sum(v == 'blocked' for v in access.values()),
                                 'unknown': sum(access.get(c['id'], 'unknown') == 'unknown' for c in self.checks)}
                self._good_summary = dict(self._summary)
                return dict(self._summary)
        except (OSError, ValueError, KeyError) as error:
            return self._failure('Lecture indisponible : ' + str(error))

    def _merge_live(self, snapshot, marker):
        """Overlay the running game's bools on the save's; None when not usable.

        Live bools are used only when the running game also carries this seed's marker
        (title screen, another seed or a game not started: save only). The live Bool64bitKey
        flags replace the save's when they could be read; otherwise they stay from the save.
        """
        from oot_rando.tracker.live_memory import LiveUnavailable
        try:
            live = self.live.snapshot()
        except LiveUnavailable as error:
            self.live_status = str(error)
            return None
        if live['bool'].get(marker) is not True:
            self.live_status = 'the running game is not this seed\'s'
            return None
        snapshot['bool'] = {**snapshot['bool'], **live['bool']}
        self.live_bool64 = live.get('bool64_complete', False)
        if self.live_bool64:
            snapshot['bool64'] = live['bool64']
        return live['sha256']

    def _failure(self, message, reset=False):
        with self._lock:
            # A different slot must never inherit collection from the previous one.
            if reset or (self._source_path and str(self.save_path).strip() != self._source_path):
                self._automatic, self._access, self._soul_reasons = set(), {}, {}
                self._inventory = (Counter(), set())
                from oot_rando.tracker.dpad_state import default_dpad_state
                self._dpad = default_dpad_state()
                self._goal = False
                self._fingerprint, self._observed, self._source_path = None, False, ''
                self._good_summary = None
                self._summary.update(updated_at='', automatic=0, available=0, blocked=0, unknown=len(self.checks))
            self._summary['status'] = message + (' • last state kept' if self._observed else '')
            return dict(self._summary)
