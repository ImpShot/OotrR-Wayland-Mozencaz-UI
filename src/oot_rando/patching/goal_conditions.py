"""Counted goals as GameData BoolExp programs: "at least N" rewards, tokens or hearts.

Used by the rainbow bridge (``story_fixes.scene_expressions``) and by Ganon's Boss Key
given on a goal (``patching/ganon_key.py``).

GameData BoolExp programs are postfix (``soul_adapter``): push Bool ``[0, hash]``, push
BoolExp ``[10, hash]``, AND ``[3]``, OR ``[4]``, NOT ``[5]``. An Int is compared to a constant
by ``[8, hash, value]`` (the native cucco counts: ``MiniGame_CatchCucco_PutsInFence``, one
program per value, gamedata_survey 05/12).

* rewards (stones, medallions, both): saved ``IsGet.<actor>`` Bools. "At least N of them" is
  built from small helper BoolExps, E(k, i) = "at least k among names[i:]":
  ``(names[i] AND E(k-1, i+1)) OR E(k, i+1)``, so no program grows with the number of
  combinations; all of them and one of them are plain AND / OR chains;
* Gold Skulltula Tokens: the saved Int ``PouchData.Item_Token_Gold.StockNum`` (tokens never
  leave the pouch): equal to N, N+1... 100;
* hearts: the saved Int ``PlayerStatus.MaxLife``, in quarter hearts (12 on a new game, three
  hearts, ints_survey 05/12): equal to 4N ... 80 (20 hearts).

Each value tested equal, OR'ed: right whether the comparison code means "equal" or "at least".
Not validated in game.
"""
from oot_rando.catalog.hashing import murmur3

STONES = tuple('IsGet.Item_Stone_' + name for name in ('Forest', 'Fire', 'Water'))
MEDALLIONS = tuple('IsGet.Item_Medal_' + name for name in ('Forest', 'Fire', 'Water', 'Shadow', 'Spirit', 'Light'))
REWARD_FLAGS = {'stones': STONES, 'medallions': MEDALLIONS, 'dungeons': MEDALLIONS + STONES}
TOKENS = 'PouchData.Item_Token_Gold.StockNum'
MAX_LIFE = 'PlayerStatus.MaxLife'
QUARTERS = 4
COUNT_INTS = {'tokens': (TOKENS, 1, 100), 'hearts': (MAX_LIFE, QUARTERS, 20)}
INT_EQUAL = 8
# Words of the sign before the bridge (and of the key line), by mode: (one, several).
GOAL_WORDS = {'stones': ('Spiritual Stone', 'Spiritual Stones'), 'medallions': ('Medallion', 'Medallions'),
              'dungeons': ('Dungeon Reward', 'Dungeon Rewards'),
              'tokens': ('Gold Skulltula Token', 'Gold Skulltula Tokens'), 'hearts': ('Heart', 'Hearts')}


def _chain(names, op):
    program = [[0, murmur3(names[0])]]
    for name in names[1:]:
        program.extend([[0, murmur3(name)], [op]])
    return program


def at_least(prefix, mode, count):
    """``(program, helpers)``: the BoolExp program "at least ``count`` of ``mode``" and the helper
    BoolExps it reads ({name: program}), named ``<prefix><k>_<i>``."""
    if mode in COUNT_INTS:
        name, scale, top = COUNT_INTS[mode]
        if not 1 <= count <= top:
            raise ValueError(f'{mode}: count out of range: {count}')
        values = range(count * scale, top * scale + 1)
        program = []
        for index, value in enumerate(values):
            program.append([INT_EQUAL, murmur3(name), value])
            if index:
                program.append([4])
        return program, {}
    names = REWARD_FLAGS[mode]
    if not 1 <= count <= len(names):
        raise ValueError(f'{mode}: count out of range: {count}')
    helpers = {}

    def program_of(k, i):
        rest = names[i:]
        if k == len(rest):
            return _chain(rest, 3)
        if k == 1:
            return _chain(rest, 4)
        return [[0, murmur3(names[i])], ref(k - 1, i + 1), [3], ref(k, i + 1), [4]]

    def ref(k, i):
        if len(names) - i == 1:              # k is 1: the last name itself
            return [0, murmur3(names[i])]
        helper = f'{prefix}{k}_{i}'
        if helper not in helpers:
            helpers[helper] = None             # reserved: the order of creation stays stable
            helpers[helper] = program_of(k, i)
        return [10, murmur3(helper)]
    return program_of(count, 0), helpers


def flags_read(mode):
    """(Bool names, Int names) a program of ``mode`` reads."""
    if mode in COUNT_INTS:
        return (), (COUNT_INTS[mode][0],)
    return REWARD_FLAGS[mode], ()


def check_names(data, mode):
    """Raise ValueError unless the GameData list holds what a program of ``mode`` reads."""
    bools, ints = flags_read(mode)
    known_bools = {int(e['Hash']) for e in data['Bool']}
    known_ints = {int(e['Hash']) for e in data['Int']}
    missing = [n for n in bools if murmur3(n) not in known_bools] + [n for n in ints if murmur3(n) not in known_ints]
    if missing:
        raise ValueError('Goal condition: missing from the game data: ' + ', '.join(missing))


def goal_text(mode, count):
    """``"6 Medallions"``, ``"1 Heart"``..."""
    one, several = GOAL_WORDS[mode]
    return f'{count} {one if count == 1 else several}'
