"""Glitchless logic engine of the remake world (:mod:`oot_rando.logic.world`).

The rule language is the OoTR/AP Python-like expression language. Helpers are
expanded as macros, setting names are folded to constants and the result is
compiled to Python closures evaluated against a :class:`State`.
"""
import ast
import copy
import re
from collections import defaultdict

from oot_rando.logic import rando_options
from oot_rando.logic.world import (REMAKE_EXIT_RULES, REMAKE_LOCATION_REGIONS,  # noqa: F401
                                   REMAKE_LOCATION_RULES, World)

from oot_rando.catalog.dungeons import GANON_TRIALS as TRIALS
STONES = ('Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire')
MEDALLIONS = ('Forest Medallion', 'Fire Medallion', 'Water Medallion', 'Shadow Medallion',
              'Spirit Medallion', 'Light Medallion')

# Values of the AP options that describe the unmodified remake. Options the
# application does not patch must keep these values, both in game and in logic.
AP_VANILLA_SETTINGS = {
    'logic_rules': 'glitchless', 'open_forest': 'closed', 'open_kakariko': 'closed',
    'open_door_of_time': False, 'spiritual_stones': rando_options.UNRECORDED['spiritual_stones'], 'zora_fountain': 'closed', 'gerudo_fortress': 'normal',
    'door_of_time_requirement': rando_options.UNRECORDED['door_of_time_requirement'],
    'open_gerudo_valley_bridge': False,
    'bridge': 'vanilla', 'bridge_stones': 3, 'bridge_medallions': 6, 'bridge_rewards': 9,
    'bridge_tokens': 100, 'bridge_hearts': 20, 'trials': 6,
    'lacs_condition': 'vanilla', 'lacs_stones': 3, 'lacs_medallions': 6, 'lacs_rewards': 9,
    'lacs_tokens': 100, 'lacs_hearts': 20, 'shuffle_ganon_bosskey': 'vanilla',
    'ganon_bosskey_stones': 3, 'ganon_bosskey_medallions': 6, 'ganon_bosskey_rewards': 9,
    'ganon_bosskey_tokens': 100, 'ganon_bosskey_hearts': 20, 'triforce_goal_per_world': 20,
    'starting_age': 'child', 'bombchus_in_logic': False, 'damage_multiplier': 'normal',
    'deadly_bonks': 'normal', 'dungeon_shortcuts': [], 'entrance_shuffle': False,
    'shuffle_dungeon_entrances': False, 'shuffle_interior_entrances': False,
    'shuffle_overworld_entrances': False, 'warp_songs': False, 'plant_beans': False,
    'free_scarecrow': False, 'big_poe_count': 10, 'big_poe_first_count': 5, 'chicken_count': 7,
    'complete_mask_quest': False, 'disable_trade_revert': False, 'fix_broken_drops': False,
    'hints': 'none', 'keysanity': False, 'shuffle_scrubs': 'off', 'shuffle_pots': 'off',
    'shuffle_child_trade': 'vanilla', 'blue_fire_arrows': False, 'had_night_start': False,
    'shuffle_master_sword': False, 'shuffle_gerudo_card': False, 'skip_child_zelda': False,
}

# Zelda's escape (the Ocarina of Time and the Song of Time), by value of ``spiritual_stones``.
# The logic files keep upstream's rules ("all"), so the world fingerprint stays upstream's; both
# values replace them when the rules compile. The Master Sword pedestal no longer waits for the
# escape (story_fixes.door_song_before_escape), so it is the same under both.
ESCAPE_RULES = {
    'song': {'HF Ocarina of Time Item': 'is_child', 'Song from Ocarina of Time': 'is_child'},
    'all': {'HF Ocarina of Time Item': 'is_child and has_all_stones',
            'Song from Ocarina of Time': "is_child and has_all_stones and 'Met Zelda'"},
    'vanilla': {'HF Ocarina of Time Item': "is_child and Goron_Ruby and Zora_Sapphire and 'Met Zelda'",
                'Song from Ocarina of Time': "is_child and Goron_Ruby and Zora_Sapphire and 'Met Zelda'"},
}


# Shop rules for unshuffled shelves (wallet for the remake's price, adult-only
# tunics, bottle, bombchu pack). The remake's wallets hold 200 / 500 / 1000
# rupees (Item_Wallet_Small / Medium / Large):
# - > 500: Goron Tunic (600) and Zora Tunic (600) need two Progressive Wallets;
# - 201..500: Bombchu 15/20/30-packs cost 210/240/300 ('Buy Bombchu (20)');
# - <= 200: Blue Fire (200), Fish (50), Arrows 50 (70), Bombs 30 (110), etc.
#   fit in the starting 200-rupee wallet.
_SHOP_WALLET1 = ('Buy Bombchu (20)',)
_SHOP_WALLET2 = ('Buy Goron Tunic', 'Buy Zora Tunic')
_SHOP_ADULT = ('Buy Goron Tunic', 'Buy Zora Tunic')
_SHOP_BOTTLE = ('Buy Blue Fire', 'Buy Blue Potion', 'Buy Bottle Bug', 'Buy Fish', 'Buy Green Potion', 'Buy Poe',
                'Buy Red Potion [30]', 'Buy Red Potion [40]', 'Buy Red Potion [50]', "Buy Fairy's Spirit",
                'Buy Red Potion for 30 Rupees', 'Buy Red Potion for 40 Rupees', 'Buy Red Potion for 50 Rupees')
_SHOP_BOMBCHU = ('Buy Bombchu (10)', 'Buy Bombchu (20)', 'Buy Bombchu (5)')
# AP item group ``logic_bottles`` (Ruto's letter and a Big Poe only count once
# delivered / sold).
LOGIC_BOTTLES = ('Bottle', 'Bottle with Milk', 'Bottle with Red Potion', 'Bottle with Green Potion',
                 'Bottle with Blue Potion', 'Bottle with Fairy', 'Bottle with Fish', 'Bottle with Blue Fire',
                 'Bottle with Bugs', 'Bottle with Poe', 'Deliver Letter', 'Sell Big Poe')


def shop_needs_wallet(item):
    """Whether ``item`` exceeds the remake's starting 200-rupee wallet."""
    return item in _SHOP_WALLET1 or item in _SHOP_WALLET2


def shop_rule(item):
    """AP ``set_shop_rules`` requirement for a location selling ``item``."""
    parts = []
    if item in _SHOP_WALLET1:
        parts.append('Progressive_Wallet')
    elif item in _SHOP_WALLET2:
        parts.append('(Progressive_Wallet, 2)')
    if item in _SHOP_ADULT:
        parts.append('is_adult')
    if item in _SHOP_BOTTLE:
        parts.append('has_bottle')
    if item in _SHOP_BOMBCHU:
        parts.append('found_bombchus')
    return ' and '.join(parts) or None


TRIAL_LOBBY = 'Ganons Castle Lobby'


def medallion_trial(region, target):
    """Trial entered by the exit ``region -> target`` (``Forest``...), else None."""
    if region != TRIAL_LOBBY:
        return None
    return next((t for t in TRIALS if target == f'Ganons Castle {t} Trial'), None)


def escape_name(name):
    return re.sub(r"['()\[\]-]", '', name.replace(' ', '_'))


# A virtual location member ``<prefix><AP location>`` counts only when that age can do
# the location (``is_child`` / ``is_adult`` true in a region reached at that age).
AGE_MEMBER_PREFIXES = {'child': 'Child|', 'adult': 'Adult|'}


# A virtual location member ``Region|<region>``: counts once that region is reached (by the
# member's age, if it has one). For sources one only has to get to: the remake's trees.
REGION_MEMBER = 'Region|'


def age_member(age, location):
    return AGE_MEMBER_PREFIXES[age] + location


def split_age_member(member):
    """``(age, AP location)`` of a virtual location member; age None: either age."""
    for age, prefix in AGE_MEMBER_PREFIXES.items():
        if member.startswith(prefix):
            return age, member[len(prefix):]
    return None, member


class State:
    __slots__ = ('counts', 'reached', 'tod')

    def __init__(self, counts=None):
        self.counts = dict(counts or {})
        self.reached = {'child': set(), 'adult': set()}
        self.tod = {'child': False, 'adult': False}

    def has(self, item, count=1):
        return self.counts.get(item, 0) >= count

    def add(self, item, count=1):
        self.counts[item] = self.counts.get(item, 0) + count

    def count(self, item):
        return self.counts.get(item, 0)


# The only shapes compile() generates (defense in depth: the settings, items and
# requirements that reach a rule come from the seed or the player and are quoted
# with repr()/int(); anything else in the generated source means a bug or an attack).
_GENERATED_NODES = (ast.Expression, ast.Lambda, ast.arguments, ast.arg, ast.BoolOp, ast.And, ast.Or,
                    ast.UnaryOp, ast.Not, ast.Compare, ast.Eq, ast.GtE, ast.Name, ast.Load, ast.Constant,
                    ast.Call, ast.Attribute, ast.Subscript, ast.Tuple, ast.List)
_GENERATED_ATTRIBUTES = {'s': {'at', 'has_bottle', 'hearts', 'reward_count', 'tod'}, 'c': {'get'}}


def check_generated(source):
    """Refuse generated rule code that is not made only of the expected shapes."""
    try:
        tree = ast.parse(source, mode='eval')
    except SyntaxError as error:
        raise ValueError('Generated rule does not parse: ' + str(error)) from None
    for node in ast.walk(tree):
        if not isinstance(node, _GENERATED_NODES):
            raise ValueError('Unexpected generated rule code: ' + type(node).__name__)
        if isinstance(node, ast.Lambda) and ([a.arg for a in node.args.args] != ['s', 'c', 'a']
                                             or node.args.defaults or node.args.vararg or node.args.kwarg
                                             or node.args.kwonlyargs or node.args.posonlyargs):
            raise ValueError('Unexpected generated rule code: lambda')
        if isinstance(node, ast.Name) and node.id not in ('s', 'c', 'a'):
            raise ValueError('Unexpected generated rule code: name ' + node.id)
        if isinstance(node, ast.Attribute) and not (isinstance(node.value, ast.Name)
                                                    and node.attr in _GENERATED_ATTRIBUTES.get(node.value.id, ())):
            raise ValueError('Unexpected generated rule code: attribute ' + node.attr)
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Attribute) or node.keywords):
            raise ValueError('Unexpected generated rule code: call')
        if isinstance(node, ast.Subscript) and not (isinstance(node.value, ast.Attribute) and node.value.attr == 'tod'):
            raise ValueError('Unexpected generated rule code: subscript')
        if isinstance(node, ast.Constant) and type(node.value) not in (str, int, bool):
            raise ValueError('Unexpected generated rule code: constant')


_RULE_FUNCTIONS = {}


def _rule_function(source):
    """The checked, evaluated lambda of generated rule code (shared by every Logic)."""
    function = _RULE_FUNCTIONS.get(source)
    if function is None:
        check_generated(source)
        function = _RULE_FUNCTIONS[source] = eval(source, {'__builtins__': {}})
    return function


class Logic:
    """Compiled AP world. ``extra_exit_requirements`` gates region entries."""

    SPECIAL_NAMES = {'has_bottle', 'at_night', 'at_day', 'at_dampe_time',
                     'current_spot_child_access', 'current_spot_adult_access',
                     'current_spot_starting_age_access'}

    def __init__(self, data, settings=None, extra_exit_requirements=None, extra_location_requirements=None):
        self.data = data
        self.settings = dict(AP_VANILLA_SETTINGS)
        self.settings.update(settings or {})
        # Items a "Souls|" guard no longer asks for: with free_scarecrow, Pierre comes with
        # the Ocarina alone (rules: helper can_call_scarecrow; guards: game/remake_world.py).
        self.waived = frozenset({'Scarecrow Song'} if self.settings.get('free_scarecrow') else ())
        required = self.settings.get('required_trials')
        if required is None:
            trials = self.settings['trials']
            required = TRIALS[:trials]
        elif not set(required) <= set(TRIALS):
            raise ValueError('Unknown trial: ' + ', '.join(sorted(set(required) - set(TRIALS))))
        self.settings['skipped_trials'] = {name: name not in required for name in TRIALS}
        self.helpers = {}
        self._cache = {}
        self._compiled = {}
        for key, body in data.helpers.items():
            match = re.fullmatch(r'(\w+)(?:\((\w+(?:,\s*\w+)*)\))?', key)
            params = [p.strip() for p in match.group(2).split(',')] if match.group(2) else []
            self.helpers[match.group(1)] = (params, self._parse(body))
        names = {}
        for item in data.item_table:
            names[escape_name(item)] = item
        remake = getattr(data, 'remake', None) or {}
        # Remake-only events ({region: {event: rule}}).
        self.remake_events = copy.deepcopy(remake.get('events') or {})
        # Remake clear events override the base boss rules. Keep those events
        # consistent with the shuffled-sword requirements of the boss rewards.
        for region in ('Phantom Ganon Boss Room', 'Twinrova Boss Room'):
            for event, rule in self.remake_events.get(region, {}).items():
                self.remake_events[region][event] = (
                    f'({rule}) and (not shuffle_master_sword or has_adult_sword '
                    'or can_use(Kokiri_Sword))')
        for event, rule in self.remake_events.get('Bongo Bongo Boss Room', {}).items():
            self.remake_events['Bongo Bongo Boss Room'][event] = rule.replace(
                'is_adult', 'has_adult_sword').replace('Kokiri_Sword', 'can_use(Kokiri_Sword)')
        events = set()
        for region in data.regions:
            for event in region.get('events', {}):
                events.add(event)
        for region_events in self.remake_events.values():
            events.update(region_events)
        for event in events:
            names.setdefault(escape_name(event), event)
        self.names = names
        self.bottles = tuple(item for item in LOGIC_BOTTLES if item in data.item_table or item in events)
        self.time_regions = set()
        self.regions = {}
        self.region_dungeon = {}
        extra_exit_requirements = extra_exit_requirements or {}
        extra_location_requirements = extra_location_requirements or {}
        self.extra_exit_requirements = extra_exit_requirements
        self.extra_location_requirements = extra_location_requirements
        self.location_region = {}
        self.location_rules = {}
        self.virtual = {}
        self.virtual_rules = {}
        # item -> (item it stands for, count): a key ring counts as all its keys.
        self.bundles = {}
        self.referenced = set()
        self._region = None  # region being compiled (for here())
        self._night_needs_song = False
        for region in data.regions:
            name = region['region_name']
            self.region_dungeon[name] = region.get('dungeon')
            if region.get('time_passes'):
                self.time_regions.add(name)
        moved = defaultdict(dict)
        for region in data.regions:
            for location, rule in region.get('locations', {}).items():
                source, target = REMAKE_LOCATION_REGIONS.get(location, (None, None))
                if source == region['region_name']:
                    moved[target][location] = rule
        for region in data.regions:
            name = region['region_name']
            self._region = name
            compiled = {'exits': [], 'locations': [], 'events': []}
            for target, rule in region.get('exits', {}).items():
                rule = REMAKE_EXIT_RULES.get(f'{name} -> {target}', rule)
                if (name, target) == ('Temple of Time', 'Beyond Door of Time'):
                    stones = {'all': 'has_all_stones', 'vanilla': 'Goron_Ruby and Zora_Sapphire',
                              'song': 'True'}[self.settings['door_of_time_requirement']]
                    rule = f'open_door_of_time or (can_play(Song_of_Time) and ({stones}))'
                trial = medallion_trial(name, target)
                if trial and self.settings.get('medallion_locked_trials'):
                    # Medallion locked trials: the trial door opens with its medallion only.
                    rule = f'({rule}) and {trial}_Medallion'
                requirement = extra_exit_requirements.get((name, target))
                compiled['exits'].append((target, self.compile(rule, requirement)))
            own = {l: r for l, r in region.get('locations', {}).items()
                   if REMAKE_LOCATION_REGIONS.get(l, (None,))[0] != name}
            for location, rule in dict(own, **moved.get(name, {})).items():
                # Drawing the sword is a shuffled reward; reaching its pedestal
                # still grants the separate, unshuffled Time Travel location.
                if location == 'ToT Master Sword':
                    rule = REMAKE_LOCATION_RULES.get('Master Sword Pedestal', rule)
                rule = REMAKE_LOCATION_RULES.get(location, rule)
                if not REMAKE_LOCATION_RULES and location == 'Market Night Green Rupee Crate 3':
                    rule = rule.replace('at_night (', 'at_night and (')
                if location == 'Dodongos Cavern GS Side Room Near Lower Lizalfos':
                    dc_liz = extra_exit_requirements.get(
                        ('Dodongos Cavern Before Upper Lizalfos', 'Dodongos Cavern Upper Lizalfos'), ()
                    )
                    if 'Soul (Region:DodongoCavern)' in dc_liz:
                        rule = f"has_explosives or ('Soul (Region:DodongoCavern)' and ({rule}))"
                    elif 'Soul (Lizalfos)' in dc_liz:
                        rule = f"has_explosives or ('Soul (BabyDodongo)' and ({rule}))"
                rule = self._escape_rule(location, rule)
                extra_rule = shop_rule(data.vanilla_item(location))
                if extra_rule:
                    rule = f'({rule}) and ({extra_rule})'
                # AP logic_no_night_tokens_without_suns_song: a night skulltula
                # only counts with Sun's Song (waiting for the night is out of logic).
                self._night_needs_song = (self.settings.get('logic_no_night_tokens_without_suns_song')
                                          and data.location_type(location) == 'GS Token')
                compiled_rule = self.compile(rule, extra_location_requirements.get(location))
                self._night_needs_song = False
                compiled['locations'].append((location, compiled_rule))
                self.location_region.setdefault(location, name)
                self.location_rules.setdefault(location, []).append((name, compiled_rule))
            for event, rule in {**region.get('events', {}), **self.remake_events.get(name, {})}.items():
                # NPC conversations can unlock virtual events as well as item checks.
                compiled['events'].append((event, self.compile(rule, extra_location_requirements.get(event))))
            self.regions[name] = compiled
        self._region = None
        missing = {t for r in self.regions.values() for t, _ in r['exits']} - set(self.regions)
        missing |= set(self.remake_events) - set(self.regions)
        known_exits = {f"{r['region_name']} -> {t}" for r in data.regions for t in r.get('exits', {})}
        missing |= set(REMAKE_EXIT_RULES) - known_exits
        if missing:
            raise ValueError('Unknown AP regions: ' + ', '.join(sorted(missing)))

    # ------------------------------------------------------------------ rules
    def _escape_rule(self, location, rule):
        """``rule`` of a location behind Zelda's escape, as the ``spiritual_stones`` setting asks."""
        return ESCAPE_RULES[rando_options.escape_requirement(self.settings)].get(location, rule)

    @staticmethod
    def _parse(text):
        return ast.parse(' '.join(text.split()), mode='eval').body

    def _setting(self, name):
        return name in self.settings

    def _substitute(self, node, env):
        class Sub(ast.NodeTransformer):
            def visit_Name(inner, n):
                return copy.deepcopy(env[n.id]) if n.id in env else n
        node = Sub().visit(copy.deepcopy(node))

        logic = self

        class Fold(ast.NodeTransformer):
            def visit_Compare(inner, n):
                inner.generic_visit(n)
                if (len(n.ops) == 1 and isinstance(n.left, ast.Name) and isinstance(n.comparators[0], ast.Name)
                        and not logic._setting(n.left.id) and not logic._setting(n.comparators[0].id)
                        and isinstance(n.ops[0], (ast.Eq, ast.NotEq))):
                    same = n.left.id == n.comparators[0].id
                    return ast.Constant(same if isinstance(n.ops[0], ast.Eq) else not same)
                return n
        return Fold().visit(node)

    def _expand(self, node, depth=0):
        if depth > 60:
            raise ValueError('Rule expansion too deep.')
        if isinstance(node, ast.BoolOp):
            node.values = [self._expand(v, depth) for v in node.values]
            return node
        if isinstance(node, ast.UnaryOp):
            node.operand = self._expand(node.operand, depth)
            return node
        if isinstance(node, ast.Constant):
            return node
        if isinstance(node, ast.Name):
            if node.id in self.helpers and not self.helpers[node.id][0]:
                key = ('alias', node.id)
                if key not in self._cache:
                    self._cache[key] = self._expand(copy.deepcopy(self.helpers[node.id][1]), depth + 1)
                return copy.deepcopy(self._cache[key])
            if node.id in self.settings:
                return ast.Constant(self.settings[node.id])
            if node.id.startswith('logic_'):
                # Tricks: AP glitchless default is an empty logic_tricks list.
                return ast.Constant(node.id in self.settings.get('logic_tricks', ()))
            if node.id in ('True', 'False'):
                return ast.Constant(node.id == 'True')
            return node
        if isinstance(node, ast.Tuple):
            item, amount = node.elts
            amount = self._expand(amount, depth)
            if isinstance(item, ast.Name) and item.id in self.helpers and not self.helpers[item.id][0]:
                body = self.helpers[item.id][1]
                if isinstance(body, ast.Name):
                    item = body
            return ast.Tuple([item, amount], ast.Load())
        if isinstance(node, ast.Subscript):
            value = self._expand(node.value, depth)
            key = node.slice
            if isinstance(value, ast.Constant) and isinstance(value.value, dict) and isinstance(key, ast.Name):
                return ast.Constant(value.value[key.id])
            raise ValueError('Unsupported rule indexing.')
        if isinstance(node, ast.Compare):
            left = self._expand(node.left, depth)
            right = [self._expand(c, depth) for c in node.comparators]
            if isinstance(left, ast.Constant) and len(right) == 1 and isinstance(right[0], ast.Constant):
                a, b, op = left.value, right[0].value, node.ops[0]
                result = {ast.Eq: lambda: a == b, ast.NotEq: lambda: a != b, ast.In: lambda: a in b,
                          ast.NotIn: lambda: a not in b, ast.Lt: lambda: a < b, ast.Gt: lambda: a > b,
                          ast.LtE: lambda: a <= b, ast.GtE: lambda: a >= b}[type(op)]()
                return ast.Constant(bool(result))
            raise ValueError('Unresolved rule comparison: ' + ast.unparse(node))
        if isinstance(node, ast.Call):
            name = node.func.id
            if name == 'here':
                # OoTR: here(X) = X checked in this region by either age. Only the
                # bean case is opened to both ages (the child plants, the adult
                # rides): whether other changes (broken rocks…) persist across
                # ages is not proven in the remake, so they stay at the current age.
                if self._region and 'can_plant_bean' in ast.unparse(node.args[0]):
                    return ast.Call(ast.Name('at', ast.Load()),
                                    [ast.Constant(self._region), self._expand(node.args[0], depth)], [])
                return self._expand(node.args[0], depth)
            if name == 'at':
                node.args = [node.args[0], self._expand(node.args[1], depth)]
                return node
            if name.startswith('_oot_has_'):
                node.args = [self._expand(a, depth) for a in node.args]
                return node
            if name == 'region_has_shortcuts':
                return ast.Constant(False)
            if name in ('at_night', 'at_day', 'at_dampe_time'):
                if node.args:
                    raise ValueError('Invalid rule call: ' + name)
                return ast.Name(name, ast.Load())
            if name in self.helpers:
                params, body = self.helpers[name]
                if len(params) != len(node.args):
                    raise ValueError('Invalid rule call: ' + name)
                key = ('call', name, tuple(ast.dump(arg) for arg in node.args))
                if key not in self._cache:
                    self._cache[key] = self._expand(self._substitute(body, dict(zip(params, node.args))), depth + 1)
                return copy.deepcopy(self._cache[key])
            raise ValueError('Unknown rule function: ' + name)
        raise ValueError('Unsupported rule element: ' + type(node).__name__)

    def _item(self, name):
        if name in self.names:
            self.referenced.add(self.names[name])
            return self.names[name]
        raise ValueError('Unknown rule item or event: ' + name)

    def _code(self, node):
        if isinstance(node, ast.BoolOp):
            joiner = ' and ' if isinstance(node.op, ast.And) else ' or '
            return '(' + joiner.join(self._code(v) for v in node.values) + ')'
        if isinstance(node, ast.UnaryOp):
            return '(not ' + self._code(node.operand) + ')'
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool):
                return repr(node.value)
            if isinstance(node.value, str):
                self.referenced.add(node.value)
                return f'c.get({node.value!r},0)>=1'
            raise ValueError('Unexpected rule constant: ' + repr(node.value))
        if isinstance(node, ast.Name):
            special = {
                'has_bottle': 's.has_bottle()',
                'at_night': "(s.tod[a] or (c.get('Ocarina',0)>=1 and c.get('Suns Song',0)>=1))",
                'at_day': "(s.tod[a] or (c.get('Ocarina',0)>=1 and c.get('Suns Song',0)>=1))",
                'at_dampe_time': "(s.tod[a] or (c.get('Ocarina',0)>=1 and c.get('Suns Song',0)>=1))",
                '_oot_has_beans': "(c.get('Magic Bean',0)>=1 or c.get('Magic Bean Pack',0)>=1 or c.get('Buy Magic Bean',0)>=1)",
                'current_spot_child_access': "(a=='child')",
                'current_spot_adult_access': "(a=='adult')",
                'current_spot_starting_age_access': f"(a=={self.settings['starting_age']!r})",
            }
            if node.id == 'at_night' and self._night_needs_song:
                special['at_night'] = "(c.get('Ocarina',0)>=1 and c.get('Suns Song',0)>=1)"
            if node.id in special:
                if node.id.startswith('at_'):
                    self.referenced.update(('Ocarina', 'Suns Song'))
                if node.id == 'has_bottle':
                    self.referenced.update(self.bottles)
                if node.id == '_oot_has_beans':
                    self.referenced.update(('Magic Bean', 'Magic Bean Pack', 'Buy Magic Bean'))
                return special[node.id]
            return f'c.get({self._item(node.id)!r},0)>=1'
        if isinstance(node, ast.Tuple):
            item, amount = node.elts
            if not isinstance(amount, ast.Constant):
                raise ValueError('Non-constant rule quantity.')
            name = item.value if isinstance(item, ast.Constant) else self._item(item.id)
            self.referenced.add(name)
            return f'c.get({name!r},0)>={int(amount.value)}'
        if isinstance(node, ast.Call):
            name = node.func.id
            if name == 'at':
                region = node.args[0].value
                if region not in {r['region_name'] for r in self.data.regions}:
                    raise ValueError('Unknown at() region: ' + region)
                return f's.at({region!r},lambda s,c,a:{self._code(node.args[1])})'
            amount = node.args[0].value if node.args else 0
            self.referenced.update({'_oot_has_stones': STONES, '_oot_has_medallions': MEDALLIONS,
                                    '_oot_has_dungeon_rewards': STONES + MEDALLIONS,
                                    '_oot_has_hearts': ('Heart Container', 'Piece of Heart',
                                                        'Piece of Heart (Treasure Chest Game)')}.get(name, ()))
            if name == '_oot_has_stones':
                return f's.reward_count({STONES!r})>={amount}'
            if name == '_oot_has_medallions':
                return f's.reward_count({MEDALLIONS!r})>={amount}'
            if name == '_oot_has_dungeon_rewards':
                return f's.reward_count({STONES + MEDALLIONS!r})>={amount}'
            if name == '_oot_has_hearts':
                return f's.hearts()>={amount}'
            if name == '_oot_has_beans':
                return "(c.get('Magic Bean',0)>=1 or c.get('Magic Bean Pack',0)>=1 or c.get('Buy Magic Bean',0)>=1)"
        if isinstance(node, ast.Name) and node.id == '_oot_has_beans':
            return "(c.get('Magic Bean',0)>=1 or c.get('Magic Bean Pack',0)>=1 or c.get('Buy Magic Bean',0)>=1)"
        raise ValueError('Cannot generate rule: ' + ast.unparse(node))

    def compile(self, rule, extra_items=None):
        # The generated code depends on the rule, the region (here()) and the night
        # flag only: identical rules (most of them) are expanded once per Logic.
        key = (rule, self._region if 'here' in rule else None, self._night_needs_song)
        cached = self._compiled.get(key)
        if cached is None:
            before = set(self.referenced)
            try:
                code = self._code(self._expand(self._parse(rule)))
            except ValueError as error:
                raise ValueError(f'{error} — rule: {" ".join(rule.split())[:200]}') from None
            cached = self._compiled[key] = (code, frozenset(self.referenced - before))
        code, referenced = cached
        self.referenced.update(referenced)
        if extra_items:
            self.referenced.update(extra_items)
            code = '(' + code + ' and ' + ' and '.join(f'c.get({i!r},0)>=1' for i in sorted(extra_items)) + ')'
        return _rule_function('lambda s,c,a:' + code)

    # ----------------------------------------------------------------- search
    def new_state(self, counts=None):
        counts = dict(counts or {})
        for item, (key, number) in self.bundles.items():
            if counts.get(item):
                counts[key] = counts.get(key, 0) + number * counts[item]
        state = _SearchState(self, counts)
        return state

    def sweep(self, placements, state=None, record_spheres=False):
        """Collect everything reachable. ``placements`` maps location → item.

        Locations absent from ``placements`` hold nothing. Returns
        ``(state, collected, spheres)``.
        """
        state = state or self.new_state()
        collected = set()
        spheres = []
        while True:
            self._expand_regions(state)
            new = []
            for region_name in sorted(state.reached['child'] | state.reached['adult']):
                for location, rule in self.regions[region_name]['locations']:
                    if location in collected or location not in placements:
                        continue
                    for age in ('child', 'adult'):
                        if region_name in state.reached[age] and rule(state, state.counts, age):
                            new.append(location)
                            break
            # The state does not change during this pass: memoize member access
            # (area-wide virtual locations share hundreds of AP members).
            access = {}

            def reachable(member):
                if member not in access:
                    access[member] = self.accessible(state, member)
                return access[member]

            for name, members in self.virtual.items():
                if name in collected or name not in placements:
                    continue
                if all(reachable(member) for member in members):
                    new.append(name)
            for name, rule in self.virtual_rules.items():
                if name in collected or name not in placements:
                    continue
                if rule(state, state.counts, 'child'):
                    new.append(name)
            new = sorted(set(new))
            if not new:
                break
            spheres.append(new)
            for location in new:
                collected.add(location)
                item = placements[location]
                if item:
                    state.add(item)
        return state, collected, spheres

    def _expand_regions(self, state):
        changed = True
        if not state.reached['child'] and not state.reached['adult']:
            state.reached['child'].add('Root')
            state.reached['adult'].add('Root')
        while changed:
            changed = False
            for age in ('child', 'adult'):
                reached = state.reached[age]
                frontier = list(reached)
                while frontier:
                    region_name = frontier.pop()
                    if region_name in self.time_regions:
                        state.tod[age] = True
                    for target, rule in self.regions[region_name]['exits']:
                        if target not in reached and rule(state, state.counts, age):
                            reached.add(target)
                            frontier.append(target)
                            changed = True
            for age in ('child', 'adult'):
                for region_name in list(state.reached[age]):
                    for event, rule in self.regions[region_name]['events']:
                        if state.counts.get(event, 0) < 1 and rule(state, state.counts, age):
                            state.counts[event] = 1
                            changed = True
            if changed:
                continue
            # Exits blocked earlier may now pass thanks to new events or tod.
            for age in ('child', 'adult'):
                for region_name in list(state.reached[age]):
                    for target, rule in self.regions[region_name]['exits']:
                        if target not in state.reached[age] and rule(state, state.counts, age):
                            state.reached[age].add(target)
                            changed = True

    def accessible(self, state, location):
        if location in self.virtual_rules:
            return bool(self.virtual_rules[location](state, state.counts, 'child'))
        if location.startswith('Souls|'):
            return all(state.counts.get(item, 0) >= 1 or item in self.waived for item in location.split('|')[1:])
        only, location = split_age_member(location)
        if location.startswith(REGION_MEMBER):         # being in a region is enough (trees)
            region = location[len(REGION_MEMBER):]
            return any(region in state.reached[age] for age in ((only,) if only else ('child', 'adult')))
        for region_name, rule in self.location_rules.get(location, ()):
            for age in (only,) if only else ('child', 'adult'):
                if region_name in state.reached[age] and rule(state, state.counts, age):
                    return True
        return False

    def location_names(self):
        return set(self.location_region)


class _SearchState(State):
    __slots__ = ('logic',)

    def __init__(self, logic, counts=None):
        super().__init__(counts)
        self.logic = logic

    def add(self, item, count=1):
        super().add(item, count)
        bundle = self.logic.bundles.get(item)
        if bundle:   # key ring: every small key of its dungeon at once
            super().add(bundle[0], bundle[1] * count)

    def has_bottle(self):
        return any(self.counts.get(b, 0) for b in self.logic.bottles)

    def reward_count(self, names):
        return sum(1 for n in names if self.counts.get(n, 0))

    def hearts(self):
        pieces = self.counts.get('Piece of Heart', 0) + self.counts.get('Piece of Heart (Treasure Chest Game)', 0)
        return 3 + self.counts.get('Heart Container', 0) + pieces // 4

    def at(self, region, rule):
        for age in ('child', 'adult'):
            if region in self.reached[age] and rule(self, self.counts, age):
                return True
        return False

    def copy(self):
        other = _SearchState(self.logic, self.counts)
        other.reached = {k: set(v) for k, v in self.reached.items()}
        other.tod = dict(self.tod)
        return other


def forging_rule(recipe, options, soul_items=None):
    """Return ``(rule_expr, extra_items)`` for virtual forging location ``Craft|<recipe.id>``."""
    from oot_rando.catalog.forging import recipe_cost, wallet_tier
    if recipe.smithy == 'medigoron':
        clauses = ["at('Goron City', can_blast_or_smash or Progressive_Strength_Upgrade)"]
    elif recipe.smithy == 'biggoron':
        clauses = ["at('Death Mountain Summit', is_adult)"]
    else:
        raise ValueError(f'Unknown smithy: {recipe.smithy!r}')
    if recipe.prereq is not None:
        item, count = recipe.prereq
        clauses.append(f'({escape_name(item)}, {count})')
    w = wallet_tier(recipe_cost(recipe, options.get('forging_cost_tier', 'normal')))
    if w == 1:
        clauses.append('Progressive_Wallet')
    elif w >= 2:
        clauses.append(f'(Progressive_Wallet, {w})')
    if options.get('forging_membership_card', True) and recipe.smithy == 'biggoron':
        clauses.append("(Claim_Check or (guarantee_trade_path and ('Eyedrops Access' or (Eyedrops and disable_trade_revert))))")
    extra_items = list(recipe.components)
    npc_mode = options.get('shuffle_npc_souls', 'off')
    if npc_mode in ('named', 'all'):
        soul = 'Soul (NPC:Medigoron)' if recipe.smithy == 'medigoron' else 'Soul (NPC:Biggoron)'
        if soul_items is None or soul in soul_items:
            extra_items.append(soul)
    elif npc_mode == 'regional':
        soul = 'Soul (NPC:Region:GoronCity)' if recipe.smithy == 'medigoron' else 'Soul (NPC:Region:DeathMountainTrail)'
        if soul_items is None or soul in soul_items:
            extra_items.append(soul)
    if options.get('shuffle_languages', 'off') != 'off':
        lang = 'Soul (Lang:Goron)'
        if soul_items is None or lang in soul_items:
            extra_items.append(lang)
    return ' and '.join(clauses), tuple(extra_items)


def register_forging_rules(logic, options, recipes=None, soul_items=None):
    """Compile active ``Craft|<recipe.id>`` virtual rules into ``logic.virtual_rules``."""
    from oot_rando.catalog.forging import active_recipes
    selected = active_recipes(options) if recipes is None else recipes
    for recipe in selected:
        rule_str, extra_items = forging_rule(recipe, options, soul_items=soul_items)
        logic.virtual_rules[f'Craft|{recipe.id}'] = logic.compile(rule_str, extra_items)


def vanilla_placements(data, logic, locations=None):
    """Vanilla items for every AP location present in the compiled regions."""
    result = {}
    for location in locations if locations is not None else logic.location_names():
        item = data.vanilla_item(location)
        kind = data.location_type(location)
        if kind in ('HintStone', 'Hint') or item is None:
            result[location] = None
            continue
        result[location] = item
    return result
