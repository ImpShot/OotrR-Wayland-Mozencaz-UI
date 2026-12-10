"""Archipelago-style options of the complete randomizer.

Each option keeps its AP OoT name and values so that an AP YAML can be imported.
A value is *supported* only when the generator changes the game **and** the
solver consistently. Unsupported values stay visible in the interface, greyed,
with their reason, and the backend refuses them.
"""
from dataclasses import dataclass

OK = None  # marker: supported value
# The two Death Mountain Crater Skulltulas live on the inaccessible child map.
# The remake world can collect 98 native tokens, even when they are shuffled.
MAX_GOAL_TOKENS = 98
TOKEN_GOAL_MODES = {'bridge_tokens': 'bridge', 'ganon_bosskey_tokens': 'shuffle_ganon_bosskey'}


@dataclass(frozen=True)
class Option:
    name: str
    tab: str
    label: str
    values: tuple            # ((value, label, reason_or_None), …) or None for bool
    default: object
    help: str = ''
    kind: str = 'choice'     # choice | bool | int | items (AP item name -> count) | list (subset of values)
    minimum: int = 0
    maximum: int = 0
    supported_ints: tuple = ()
    experimental: tuple = ()  # supported values requiring an in-game pilot
    random: bool = False      # int: 'random' is also a value (drawn from the seed)
    named: tuple = ()         # int: other named values ('vanilla'...)

    def supported(self, value):
        if self.kind in ('items', 'list'):
            return True
        if self.kind == 'bool':
            return dict(self.values)[value] is OK
        if self.kind == 'int':
            return value in self.supported_ints
        return any(v == value and reason is OK for v, _, reason in self.values)

    def reason(self, value):
        if self.kind in ('items', 'list'):
            return None
        if self.kind == 'bool':
            return dict(self.values).get(value)
        if self.kind == 'int':
            return None if value in self.supported_ints else 'Value differs from the vanilla game: no adapter.'
        for v, _, reason in self.values:
            if v == value:
                return reason
        return 'Unknown value.'

    def allowed(self):
        if self.kind == 'items':
            return ()
        if self.kind == 'list':
            return tuple(v for v, _, _ in self.values)
        if self.kind == 'bool':
            return (False, True)
        if self.kind == 'int':
            return (tuple(self.named) + tuple(range(self.minimum, self.maximum + 1))
                    + (('random',) if self.random else ()))
        return tuple(v for v, _, _ in self.values)


NO_ADAPTER = 'No proven game adapter for this value.'
PILOT = ('Adapter built and checked statically; in-game behaviour still to be confirmed by a pilot. '
         'Every ticked category is shuffled together.')
NO_EVENT = 'Event or NPC: reward adapter still to be written and proven in game.'
GENERIC_KEYS = 'Remake keys are generic (credited to the current dungeon): impossible outside the dungeon.'
# Items that can be held from the start (silent pouch add at the end of the opening).
# Trade items and dungeon items have no pouch actor of their own yet.
STARTABLE_ITEMS = (
    'Kokiri Sword', 'Biggoron Sword', 'Deku Shield', 'Hylian Shield', 'Mirror Shield',
    'Goron Tunic', 'Zora Tunic',
    'Slingshot', 'Bow', 'Boomerang', 'Progressive Hookshot', 'Megaton Hammer', 'Lens of Truth',
    'Bomb Bag', 'Bombchus (10)', 'Fire Arrows', 'Ice Arrows', 'Light Arrows', 'Dins Fire', 'Farores Wind', 'Nayrus Love',
    'Iron Boots', 'Hover Boots', 'Progressive Strength Upgrade', 'Progressive Scale', 'Progressive Wallet',
    'Deku Nut Capacity', 'Deku Stick Capacity', 'Magic Meter', 'Double Defense', 'Ocarina', 'Bottle',
    'Bottle with Milk', 'Zeldas Letter', 'Stone of Agony', 'Heart Container', 'Piece of Heart',
    'Gold Skulltula Token', 'Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire', 'Forest Medallion',
    'Fire Medallion', 'Water Medallion', 'Spirit Medallion', 'Shadow Medallion', 'Light Medallion',
    'Zeldas Lullaby', 'Eponas Song', 'Sarias Song', 'Suns Song', 'Song of Time', 'Song of Storms',
    'Minuet of Forest', 'Bolero of Fire', 'Serenade of Water', 'Requiem of Spirit', 'Nocturne of Shadow',
    'Prelude of Light',
)
MAX_START_COUNT = 100
KEY_RING_DUNGEONS = ('Forest Temple', 'Fire Temple', 'Water Temple', 'Shadow Temple', 'Spirit Temple',
                     'Bottom of the Well', 'Gerudo Training Ground', 'Ganons Castle')

OPTIONS = [
    # ------------------------------------------------------------------ Logic
    Option('logic_rules', 'Logic', 'Logic rules',
           (('glitchless', 'Glitchless (AP glitchless)', OK),
            ('glitched', 'Glitched', 'The N64 glitched rules do not describe the remake.'),
            ('no_logic', 'No logic', 'Refused: may block the game.')), 'glitchless',
           'Built-in glitchless logic (remake world).'),
    Option('logic_tricks', 'Logic', 'Tricks',
           (('none', 'None (AP default)', OK),
            ('custom', 'Custom list', 'N64 tricks are not checked in the remake.')), 'none'),
    Option('accessibility', 'Logic', 'Accessibility',
           (('full', 'Every location reachable', OK),
            ('minimal', 'Only victory guaranteed', OK)), 'full',
           'Always checked by a second, independent solver after placement.'),
    Option('seed_pacing', 'Logic', 'Seed pacing',
           (('breezy', 'Breezy / Open (broad early access, low backtracking)', OK),
            ('balanced', 'Balanced / Anti-slog (steady progression, blocks marathon chains)', OK),
            ('deep', 'Deep / Unrestricted (classic full-depth chains)', OK)), 'balanced',
           'Controls progression sphere depth and backtracking across Hyrule: Breezy places progression '
           'items broadly for fast open routing, Balanced prevents extreme marathon dependency chains, '
           'and Deep preserves classic unrestricted deep-chain placement.'),
    Option('logic_no_night_tokens_without_suns_song', 'Logic',
           'Night skulltulas without Sun\'s Song out of logic',
           ((False, OK), (True, OK)), False, "Night skulltulas count only with the Ocarina and Sun's Song.",
           kind='bool'),
    # ------------------------------------------------------------------ World
    Option('open_kakariko', 'World', 'Kakariko gate',
           (('closed', 'Closed (Zelda\'s Letter)', OK), ('zelda', 'Open after the letter', NO_ADAPTER),
            ('open', 'Open', OK)), 'closed',
           'Choose whether the guard at the Kakariko gate to Death Mountain Trail requires Zelda\'s Letter '
           'or leaves the gate open from the start. When open and quest rewards are shuffled, Zelda grants '
           'a randomized item instead of Zelda\'s Letter.'),
    Option('open_door_of_time', 'World', 'Door of Time open',
           ((False, OK), (True, OK)), False,
           'Opens the Door of Time from the start so the Master Sword can be pulled without the Spiritual '
           'Stones or the Song of Time. Zelda\'s escape still grants the Ocarina of Time and Song of Time.',
           kind='bool'),
    Option('door_of_time_requirement', 'World', 'Door of Time requirements',
           (('all', 'Ocarina + Song of Time + three stones', OK),
            ('vanilla', 'Ocarina + Song of Time + Ruby and Sapphire', OK),
            ('song', 'Ocarina + Song of Time', OK)), 'song',
           'Play the Song of Time with an ocarina at the Door of Time. Choose whether opening it also requires '
           'all three Spiritual Stones, only the Goron Ruby and Zora Sapphire, or no stones. '
           'Door of Time open overrides this choice. The stones for Zelda\'s escape are a separate setting.'),
    Option('spiritual_stones', 'World', 'Require Spiritual Stones',
           (('all', 'Require all', OK), ('vanilla', 'Vanilla', OK)), 'all',
           'Which Spiritual Stones trigger Zelda\'s escape from Hyrule Castle to grant the Ocarina of Time and '
           'Song of Time. Require all needs all three stones; Vanilla needs only the Goron Ruby and Zora Sapphire.'),
    Option('zora_fountain', 'World', 'King Zora',
           (('closed', 'Ruto\'s Letter required', OK), ('adult', 'Moved for adult', NO_ADAPTER),
            ('open', 'Always moved', OK)), 'closed',
           'Always moved starts King Zora aside so Zora\'s Fountain can be entered without Ruto\'s Letter '
           '(the letter is then no longer delivered for an empty bottle).'),
    Option('gerudo_fortress', 'World', 'Gerudo Fortress',
           (('normal', 'Four carpenters', OK), ('fast', 'One carpenter', OK),
            ('open', 'Open', 'The Gerudo Membership Card is handed over by the rescue of the last '
             'carpenter: with every carpenter free from the start its check would be lost.')), 'normal',
           'One carpenter completes Gerudo Fortress as soon as the first carpenter in any cell is freed, '
           'granting the rescue reward and unlocking the remaining cells.'),
    Option('open_gerudo_valley_bridge', 'World', 'Gerudo Valley bridge repaired',
           ((False, OK), (True, OK)), False,
           'Repairs the Gerudo Valley bridge from the start so adult Link can cross on foot without Epona '
           'or the Longshot. The carpenters remain in their cells for the Gerudo Membership Card rescue.',
           kind='bool'),
    Option('starting_age', 'World', 'Starting age',
           (('child', 'Child', OK), ('adult', 'Adult', OK), ('random', 'Random', NO_ADAPTER)), 'child',
           'Adult begins a new game as adult Link in the Temple of Time with the Door of Time open, the '
           'Master Sword equipped, and two-way time travel unlocked at the pedestal (requires a new save).'),
    # ------------------------------------------------------------------- Goal
    Option('bridge', 'Goal', 'Rainbow Bridge',
           (('vanilla', 'Shadow and Spirit medallions (vanilla)', OK), ('open', 'Open', NO_ADAPTER),
            ('stones', 'Spiritual Stones', OK), ('medallions', 'Medallions', OK),
            ('dungeons', 'Dungeon Rewards', OK), ('tokens', 'Gold Skulltula Tokens', OK),
            ('hearts', 'Hearts', OK), ('random', 'Random', OK)), 'vanilla',
           'What raises the bridge to Ganon\'s Castle. Vanilla: the Shadow and Spirit Medallions (Zelda\'s '
           'revelation no longer needed). Spiritual Stones, Medallions (Light included), Dungeon Rewards '
           '(stones and medallions), Gold Skulltula Tokens or Hearts: the number set below. Random: one of '
           'these, with a random number. A sign before the bridge tells what it needs. The logic requires '
           'the same. To be confirmed in game.',
           experimental=('stones', 'medallions', 'dungeons', 'tokens', 'hearts', 'random')),
    *(Option(name, 'Goal', label, None, top, kind='int', minimum=1, maximum=top,
             supported_ints=tuple(range(1, top + 1)) + ('random',),
             experimental=tuple(range(1, top + 1)) + ('random',), random=True,
             help=f'With the "{mode}" bridge: how many are needed (1 to {top}, or random).')
      for name, label, mode, top in (
          ('bridge_stones', 'Bridge: Spiritual Stones needed', 'Spiritual Stones', 3),
          ('bridge_medallions', 'Bridge: Medallions needed', 'Medallions', 6),
          ('bridge_rewards', 'Bridge: Dungeon Rewards needed', 'Dungeon Rewards', 9),
          ('bridge_tokens', 'Bridge: Gold Skulltula Tokens needed', 'Gold Skulltula Tokens', MAX_GOAL_TOKENS),
          ('bridge_hearts', 'Bridge: Hearts needed', 'Hearts', 20))),
    Option('ganon_trials', 'Goal', 'Ganon\'s Castle trials',
           (('set', 'Set number', OK), ('skip', 'Skip', OK), ('random', 'Random number', OK)), 'set',
           'Skip dispels the Ganon\'s Tower barrier from the start. Set number picks that many trials at '
           'random (6 requires all six); Random number draws 0 to 6 trials for the seed. Inactive trials '
           'remain open for their chests.'),
    Option('trials', 'Goal', 'Number of trials', None, 6, kind='int',
           minimum=0, maximum=6, supported_ints=tuple(range(7)),
           help='How many randomly chosen trials are required when Ganon\'s Castle trials is Set number (0 to 6).'),
    Option('medallion_locked_trials', 'Goal', 'Medallion locked trials', ((False, OK), (True, OK)), False,
           'Locks each Ganon\'s Castle trial door until you hold its matching Medallion.',
           kind='bool'),
    Option('shuffle_ganon_bosskey', 'Goal', 'Ganon\'s Boss Key',
           (('vanilla', 'Vanilla', OK), ('remove', 'Removed', NO_ADAPTER), ('dungeon', 'Own Dungeon', OK),
            ('overworld', 'Overworld Only', OK), ('any_dungeon', 'Any Dungeon', OK), ('keysanity', 'Anywhere', OK),
            ('stones', 'Spiritual Stones', OK), ('medallions', 'Medallions', OK),
            ('dungeons', 'Dungeon Rewards', OK), ('tokens', 'Gold Skulltula Tokens', OK), ('hearts', 'Hearts', OK)),
           'vanilla',
           'Vanilla: in its chest of Ganon\'s Tower. Own Dungeon: anywhere inside Ganon\'s Castle. Overworld '
           'Only: anywhere outside the dungeons. Any Dungeon: inside a dungeon, not necessarily Ganon\'s Castle. '
           'Anywhere: anywhere in the world. Spiritual Stones, Medallions, Dungeon Rewards, Gold Skulltula '
           'Tokens, Hearts: given automatically once you hold the number set below; its chest holds '
           'another item. To be confirmed in game.',
           experimental=('dungeon', 'overworld', 'any_dungeon', 'keysanity', 'stones', 'medallions', 'dungeons',
                         'tokens', 'hearts')),
    *(Option(name, 'Goal', label, None, top, kind='int', minimum=1, maximum=top,
             supported_ints=tuple(range(1, top + 1)), experimental=tuple(range(1, top + 1)),
             help=f'With the "{mode}" Ganon\'s Boss Key: how many give the key (1 to {top}).')
      for name, label, mode, top in (
          ('ganon_bosskey_stones', "Ganon's Boss Key: Spiritual Stones needed", 'Spiritual Stones', 3),
          ('ganon_bosskey_medallions', "Ganon's Boss Key: Medallions needed", 'Medallions', 6),
          ('ganon_bosskey_rewards', "Ganon's Boss Key: Dungeon Rewards needed", 'Dungeon Rewards', 9),
          ('ganon_bosskey_tokens', "Ganon's Boss Key: Gold Skulltula Tokens needed", 'Gold Skulltula Tokens', MAX_GOAL_TOKENS),
          ('ganon_bosskey_hearts', "Ganon's Boss Key: Hearts needed", 'Hearts', 20))),
    Option('triforce_hunt', 'Goal', 'Triforce hunt', ((False, OK), (True, NO_ADAPTER)), False, kind='bool'),
    # ------------------------------------------------------------------ Items
    Option('blue_fire_arrows', 'Items', 'Ice arrows melt red ice',
           ((False, OK), (True, OK)), False,
           'Allows Ice Arrows to melt red ice like bottled Blue Fire (requires Bow and Magic Meter).',
           kind='bool'),
    Option('shuffle_chests', 'Items', 'Content of every chest (major items included)',
           ((False, OK), (True, OK)), True, 'Shuffles items across dungeon, grotto, and overworld chests.',
           kind='bool'),
    Option('shuffle_kokiri_sword', 'Items', 'Shuffle the Kokiri Sword', ((False, OK), (True, OK)), True,
           'Shuffles the Kokiri Sword into the item pool and places another item in its Kokiri Forest chest.',
           kind='bool'),
    Option('shuffle_remake_items', 'Items', 'Shuffle remake-only Deku seeds and jars',
           ((False, OK), (True, OK)), True, 'Includes remake-specific Deku Seed and jar upgrades as non-required filler.', kind='bool'),
    Option('shuffle_song_items', 'Items', 'Songs',
           (('song', 'Vanilla', OK), ('shuffled', 'Shuffled among song locations', OK),
            ('dungeon', 'Song locations and dungeon rewards', OK),
            ('any', 'Anywhere a cutscene can give them', OK),
            ('everywhere', 'Anywhere, chests and pickups too', OK)), 'song',
           'Choose whether Ocarina songs stay at their vanilla teachers, shuffle among song checks and '
           'dungeon or quest rewards, or appear in chests and freestanding pickups as well.'),
    Option('shopsanity', 'Items', 'Shops (items shuffled per shop)',
           (('off', 'Vanilla', OK), ('1', '1 item per shop', OK), ('2', '2 items', OK),
            ('3', '3 items', OK), ('4', '4 items', OK), ('5', '5 items', OK), ('6', '6 items', OK),
            ('7', '7 items', OK), ('8', '8 items', OK), ('all', 'Whole shops (refills too)', OK),
            ('random', '1 to 4 random items', OK)), 'off',
           'Shuffles shop slots per shop into one-time 10-rupee checks. From 1 to 8 items, one copy of '
           'essential shop purchases stays on sale; Whole shops shuffles every slot and uses world refills.'),
    Option('tokensanity', 'Items', 'Gold Skulltulas',
           (('off', 'Vanilla', OK), ('dungeons', 'Dungeons', OK), ('overworld', 'Overworld', OK),
            ('all', 'All', OK)), 'off',
           'Gold Skulltulas drop randomized items instead of tokens, and their tokens join the item pool.'),
    Option('shuffle_scrubs', 'Items', 'Business Scrubs',
           (('off', 'Vanilla', OK), ('low', 'Low price (10 rupees)', OK), ('regular', 'Remake price', OK),
            ('random', 'Random prices (10 to 99 rupees)', OK)), 'off',
           PILOT + ' Single-sale remake scrubs: stick upgrade (Lost Woods bridge), nut upgrade '
           '(Lost Woods), field and crater heart pieces. "Remake price": 40 and 100 rupees '
           '(100 needs the Adult\'s Wallet). The scrub still announces its vanilla item; the item given '
           'is the placed one. Refill scrubs (3 items) and Dream World scrubs not included.',
           experimental=('low', 'regular', 'random')),
    Option('shuffle_cows', 'Items', 'Cows', ((False, OK), (True, OK)), False,
           'Playing Epona\'s Song for a cow grants a randomized item the first time, then refills milk.',
           kind='bool'),
    Option('shuffle_ocarinas', 'Items', 'Ocarinas', ((False, OK), (True, NO_EVENT)), False, kind='bool'),
    Option('shuffle_child_trade', 'Items', 'Child Trading',
           (('vanilla', 'Vanilla', OK), ('shuffle', 'Shuffled', OK), ('skip_child_zelda', 'Skip Zelda', NO_EVENT)), 'vanilla',
           'Vanilla: Malon gives the Weird Egg, which hatches into the chicken, and Zelda gives her letter. '
           'Shuffled: the Weird Egg and Zelda\'s Letter are shuffled (Malon and Zelda give random items); the '
           'egg still hatches into the chicken. The masks stay vanilla. To be validated in game.',
           experimental=('shuffle',)),
    Option('shuffle_master_sword', 'Items', 'Master Sword', ((False, OK), (True, OK)), False,
           'Shuffles the Master Sword and places a randomized item at the Pedestal of Time while keeping '
           'time travel available at the pedestal.', kind='bool'),
    Option('shuffle_gerudo_card', 'Items', 'Gerudo Membership Card', ((False, OK), (True, OK)), False,
           'Shuffles the Gerudo Membership Card and places a randomized reward on the carpenter rescue. '
           'Holding the card grants Gerudo Fortress, Training Ground, and Horseback Archery access.',
           kind='bool'),
    Option('shuffle_beans', 'Items', 'Magic beans', ((False, OK), (True, NO_EVENT)), False, kind='bool'),
    Option('shuffle_medigoron_carpet_salesman', 'Items', 'Medigoron and carpet salesman',
           ((False, OK), (True, NO_EVENT)), False, kind='bool'),
    Option('shuffle_freestanding_items', 'Items', 'Freestanding rupees and hearts',
           (('off', 'Vanilla', OK), ('dungeons', 'Dungeons', OK), ('overworld', 'Overworld', OK),
            ('all', 'All', OK)), 'off',
           'Shuffles freestanding Pieces of Heart, hearts, and rupees lying in dungeons or the overworld.'),
    Option('shuffle_npc_gifts', 'Items', 'NPC gifts and minigames',
           ((False, OK), (True, OK)), False,
           PILOT + ' Out of scope: trades up to the Biggoron Sword, songs, boss rewards, '
           'child trade, cows, masks, great fairies.', kind='bool', experimental=(True,)),
    Option('adult_trade', 'Items', 'Adult Trading',
           (('vanilla', 'Vanilla', OK), ('reduced', 'Vanilla Reduced', OK),
            ('cucco_claim', 'Pocket Cucco and Claim Check', OK), ('shuffle', 'Shuffled', OK)), 'vanilla',
           'Vanilla: every trade item at its usual character, with the vanilla timers. Vanilla Reduced: one '
           'trade item, set by the counter below, is shuffled; the quest picks up from it, the rest keeps the '
           'vanilla timers (the shuffled item itself never spoils). Pocket Cucco and Claim Check: both are '
           'shuffled; the Claim Check goes straight to Biggoron. In these two modes the cucco lady gives a '
           'random item instead of the Pocket Egg. Shuffled: every trade item shuffled and every trade a check, '
           'in any order; no timers, warping allowed. To be validated in game.',
           experimental=('reduced', 'cucco_claim', 'shuffle')),
    Option('adult_trade_count', 'Items', 'Adult Trading: item shuffled', None, 1, kind='int',
           minimum=1, maximum=10, supported_ints=tuple(range(1, 11)),
           help='With Vanilla Reduced: which trade item is shuffled, counted from the end of the sequence '
                '(1: Claim Check, 2: Eyedrops, 3: Eyeball Frog … 10: Pocket Egg).'),
    Option('shuffle_biggoron_sword', 'Items', "Shuffle Biggoron's Sword", ((False, OK), (True, OK)), True,
           "On: Biggoron gives a random item for the Claim Check and his sword is shuffled. Off: his sword "
           "stays his reward for the Claim Check.", kind='bool'),
    Option('shuffle_boss_rewards', 'Items', 'Dungeon rewards',
           (('vanilla', 'Vanilla Locations', OK), ('reward', 'Dungeon Reward Locations', OK),
            ('dungeon', 'Own Dungeon', OK), ('overworld', 'Overworld Only', OK), ('any_dungeon', 'Any Dungeon', OK),
            ('anywhere', 'Anywhere', OK)), 'vanilla',
           'Where the Spiritual Stones and Medallions can appear. Vanilla Locations: as in the game. Dungeon Reward '
           'Locations: given by the bosses (and Rauru), not necessarily the boss\'s own reward; in a multiworld '
           'they stay in their own world. Own Dungeon: each one in its own dungeon, not necessarily on the boss '
           '(the Light Medallion in the Temple of Time). Overworld Only: outside the dungeons. Any Dungeon: inside '
           'the dungeons. Anywhere: anywhere in the world. The game scenes are kept, only the item given changes.',
           experimental=('reward', 'dungeon', 'overworld', 'any_dungeon', 'anywhere')),
    Option('shuffle_boss_hearts', 'Items', 'Boss heart containers',
           ((False, OK), (True, OK)), True,
           'The heart container each boss leaves is shuffled. It is placed as soon as the boss room is entered.',
           kind='bool'),
    Option('shuffle_freestanding_hearts', 'Items', 'Freestanding heart pieces',
           ((False, OK), (True, OK)), True,
           'The pieces of heart lying in the world are shuffled, anywhere. Pieces from chests, characters, '
           'minigames and scrubs follow their own options.', kind='bool'),
    Option('shuffle_great_fairies', 'Items', 'Great Fairies',
           ((False, OK), (True, OK)), False,
           'Shuffles Great Fairy spells (Din\'s Fire, Farore\'s Wind, Nayru\'s Love), Magic Meter upgrades, '
           'and Double Defense.',
           kind='bool'),
    Option('shuffle_quest_rewards', 'Items', 'Quest rewards',
           ((False, OK), (True, OK)), False,
           'Fairy Ocarina (Saria), Ocarina of Time, Light Arrows, Fire Arrows (Lake Hylia sun), Ruto\'s Letter. '
           'Zelda\'s Letter follows Child Trading, Biggoron\'s Sword its own option. '
           'Vanilla cutscene kept, only the item given changes. To be validated in game. Out of scope: trade items, songs.', kind='bool', experimental=(True,)),
    Option('shuffle_pots', 'Items', 'Pots (as checks)',
           (('off', 'Vanilla', OK), ('all', 'All', OK)), 'off',
           'Pots grant a randomized item the first time they are broken.'),
    Option('shuffle_crates', 'Items', 'Crates (as checks)',
           (('off', 'Vanilla', OK), ('all', 'All', OK)), 'off',
           'Wooden crates grant a randomized item the first time they are broken.'),
    Option('shuffle_beehives', 'Items', 'Beehives', ((False, OK), (True, OK)), False,
           'Beehives in grottos and dungeons drop a randomized item the first time they are knocked down.',
           kind='bool'),
    Option('shuffle_bushes', 'Items', 'Bushes and grass (as checks)', ((False, OK), (True, OK)), False,
           'Bushes and grass patches drop a randomized item the first time they are cut.', kind='bool'),
    Option('shuffle_rocks', 'Items', 'Rocks and stones (as checks)', ((False, OK), (True, OK)), False,
           'Rocks and boulders drop a randomized item the first time they are lifted or blown up.', kind='bool'),
    Option('shuffle_trees', 'Items', 'Trees (as checks)', ((False, OK), (True, OK)), False,
           'Rolling into eligible trees drops a randomized item the first time.', kind='bool'),
    Option('shuffle_signs', 'Items', 'Wooden signs (as checks)', ((False, OK), (True, OK)), False,
           'Cutting small wooden post signs with a sword drops a randomized item the first time (separate Child and Adult checks).', kind='bool'),
    Option('shuffle_frog_song_rupees', 'Items', 'Frog song rupees', ((False, OK), (True, NO_EVENT)), False, kind='bool'),
    Option('start_inventory_from_pool', 'Items', 'Starting inventory',
           None, {}, 'Items held from the start (removed from the item pool), such as equipment, '
           '"Goron Tunic", "Zora Tunic", "Heart Container", "Piece of Heart", or songs ("Sarias Song").', kind='items'),
    Option('item_pool_value', 'Items', 'Item pool',
           (('balanced', 'Balanced', OK), ('plentiful', 'Plentiful (one extra copy of the major items)', OK),
            ('scarce', 'Scarce (fewer bottles and hearts)', OK),
            ('minimal', 'Minimal (one bottle, no extra hearts)', OK)), 'balanced',
           'Adjusts how many extra progression items, bottles, and hearts are placed in the item pool '
           '(replaced with or drawn from filler rupees).'),
    Option('fake_item_traps', 'Items', 'Fake item traps',
           (('none', 'None', OK), ('some', 'Some (one per major item)', OK),
            ('plentiful', 'Plentiful (two per major item, plus dungeon rewards and songs)', OK)), 'none',
           'Replaces some filler items in chests and freestanding checks with disguised freeze traps '
           '(standalone seeds only, never placed in shops or NPC gifts).'),
    # --------------------------------------------------------------- Dungeons
    Option('shuffle_mapcompass', 'Dungeons', 'Maps and compasses',
           (('vanilla', 'Vanilla', OK), ('dungeon', 'In their dungeon', OK), ('remove', 'Removed', OK),
            ('startwith', 'Start with', OK), ('any_dungeon', 'Any dungeon', OK),
            ('overworld', 'Overworld', OK), ('keysanity', 'Anywhere', OK)), 'dungeon',
           'Choose whether dungeon Maps and Compasses stay in their dungeon, start in your inventory, '
           'are removed, or shuffle across dungeons and the overworld.'),
    Option('shuffle_smallkeys', 'Dungeons', 'Small keys',
           (('vanilla', 'Vanilla', OK),
            ('dungeon', 'In their dungeon (key rings)', OK),
            ('remove', 'Removed (all keys from the start)', OK),
            ('any_dungeon', 'Any dungeon (key rings)', OK), ('overworld', 'Overworld (key rings)', OK),
            ('keysanity', 'Anywhere (key rings)', OK)), 'vanilla',
           'Choose whether Small Keys stay in their vanilla chests, are granted from the start, or '
           'shuffle as dungeon-specific Key Rings.'),
    Option('shuffle_hideoutkeys', 'Dungeons', 'Gerudo hideout keys',
           (('vanilla', 'Guards', OK), ('overworld', 'Overworld', NO_EVENT), ('keysanity', 'Anywhere', NO_EVENT)), 'vanilla'),
    Option('shuffle_bosskeys', 'Dungeons', 'Boss keys',
           (('vanilla', 'Vanilla', OK), ('dungeon', 'In their dungeon', OK),
            ('remove', 'Removed (boss keys from the start)', OK),
            ('any_dungeon', 'Any dungeon', OK), ('keysanity', 'Anywhere', OK)), 'vanilla',
           'Choose whether Boss Keys stay in their own dungeon, are granted from the start, or shuffle '
           'across dungeons and the overworld.'),
    Option('key_rings', 'Dungeons', 'Key rings',
           (('off', 'None', OK), ('all', 'All dungeons', OK), ('choose', 'Chosen dungeons', OK),
            ('random', 'Random dungeons', OK)), 'off',
           'Bundles all Small Keys for a dungeon into a single Key Ring item when shuffled.'),
    Option('key_rings_list', 'Dungeons', 'Key ring dungeons',
           tuple((d, d, OK) for d in KEY_RING_DUNGEONS), (),
           'Dungeons that receive a Key Ring when Key rings is set to Chosen dungeons.', kind='list'),
    Option('dungeon_shortcuts', 'Dungeons', 'Dungeon shortcuts', (('off', 'None', OK), ('all', 'All', NO_ADAPTER)), 'off'),
    # ------------------------------------------------------------------ Souls
    Option('shuffle_enemy_spawns', 'Souls', 'Enemy souls',
           (('off', 'Off', OK), ('bosses', 'Bosses only', OK), ('regional', 'One soul per region', OK),
            ('all', 'One soul per enemy type', OK)), 'off',
           'An enemy only appears once its soul is obtained (OoTR Dev-Rob). Logic: each dungeon or boss '
           'room requires the souls present there. A new save is required.',
           experimental=('bosses', 'regional', 'all')),
    Option('shuffle_npc_souls', 'Souls', 'NPC souls',
           (('off', 'Off', OK), ('regional', 'One soul per region', OK), ('named', 'Key NPCs', OK),
            ('all', 'All NPCs', OK)), 'off',
           'NPCs only spawn once their matching NPC Soul item is obtained (requires a new save).'),
    Option('shuffle_languages', 'Souls', 'Languages',
           (('off', 'Off', OK),
            ('four', '4 languages (Hylian, Gerudo, Zora, Goron — Kokiri understood)', OK),
            ('all', '5 languages (Hylian, Gerudo, Zora, Goron, Kokiri)', OK)), 'off',
           'NPCs speak gibberish until you find their tribe\'s Language item (requires a new save).'),
    # -------------------------------------------------------- Quality of life
    Option('skip_child_zelda', 'Quality of life', 'Skip child Hyrule Castle', ((False, OK), (True, OK)), False,
           'Starts a new game with child Hyrule Castle already visited and shuffles Zelda\'s Letter and '
           'Zelda\'s Lullaby into the item pool (requires a new save).',
           kind='bool'),
    Option('no_escape_sequence', 'Quality of life', 'Skip the castle escape', ((False, OK), (True, NO_EVENT)), False, kind='bool'),
    Option('no_guard_stealth', 'Quality of life', 'Skip the castle stealth section', ((False, OK), (True, NO_EVENT)), False, kind='bool'),
    Option('no_epona_race', 'Quality of life', 'Epona without the race', ((False, OK), (True, NO_EVENT)), False, kind='bool'),
    Option('fast_chests', 'Quality of life', 'Fast chest opening', ((False, OK), (True, OK)), False,
           'Removes slow chest opening cutscenes so items are granted right away.',
           kind='bool'),
    Option('keep_minor_when_full', 'Quality of life', 'Save rupees and hearts if wallet and hearts are full',
           ((False, OK), (True, OK)), False,
           'Shuffled pots, crates, rocks, bushes, trees and beehives keep their rupees, recovery hearts and '
           'ammunition while your wallet, hearts or ammo are full: come back later for them. Off (default): '
           'the check is done once you collect it, even if the reward is wasted; a reward you leave on the '
           'ground comes back with the source. The tracker can check saved ones off anyway.',
           kind='bool'),
    Option('auto_skip_cutscenes', 'Quality of life', 'Auto-skip all cutscenes and story dialogues', ((False, OK), (True, OK)), False,
           'Automatically bypasses gameplay timeline movies and forced story/Navi dialogue sequences without pressing + or mashing A. '
           'Keeps all item grants, quest flags, shops, minigames, signs, gossip stones, and ending credits intact.',
           kind='bool'),
    Option('gossip_stall_hints', 'Quality of life', 'Gossip Stone stall hints',
           (('off', 'Off', OK),
            ('one_stage', '1-Stage (Region + check type)', OK),
            ('two_stage', '2-Stage (Region → Specific check)', OK),
            ('three_stage', '3-Stage (Region → Specific check → Exact item)', OK)), 'off',
           'Dynamic progression hints from Gossip Stones when you have gone without story or key-item '
           'progress for the stall timer duration.'),
    Option('gossip_stall_minutes', 'Quality of life', 'Stall timer before hint (minutes)', None, 30,
           'Minutes of active unpaused gameplay without progression before Gossip Stones unlock the next hint.',
           kind='int', minimum=20, maximum=60, supported_ints=tuple(range(20, 61))),
    Option('gossip_stall_followup', 'Quality of life', 'Follow-up stage timer',
           (('half', 'Half stall timer', OK),
            ('full', 'Full stall timer', OK)), 'half',
           'How long to wait for Stages 2 and 3 when still stuck on the same step '
           '(for example 15 minutes vs 30 minutes at a 30-minute stall timer).'),
    Option('gossip_stall_mask', 'Quality of life', 'Gossip Stone mask requirement',
           (('none', 'No mask required', OK),
            ('mask_of_truth', 'Require Mask of Truth', OK)), 'none',
           'No mask required lets both Child and Adult Link consult Gossip Stones directly; '
           'Require Mask of Truth keeps the vanilla mask requirement.'),
    Option('free_scarecrow', 'Quality of life', 'Free Scarecrows', ((False, OK), (True, OK)), False,
           'No need to learn Scarecrow\'s Song: taking the ocarina out where a scarecrow can appear '
           'calls him there (once he stands there, the ocarina plays as usual). Logic: every scarecrow '
           'spot needs the ocarina only. Not validated in game.',
           kind='bool', experimental=(True,)),
    Option('big_poe_first_count', 'Quality of life', 'Big Poes to bring back: 1st reward', None, 5,
           'How many Big Poes the Poe Collector requires for his 1st reward (vanilla: 5).',
           kind='int', minimum=1, maximum=9, supported_ints=tuple(range(1, 10)) + ('random',),
           experimental=tuple(v for v in range(1, 10) if v != 5) + ('random',), random=True),
    Option('big_poe_count', 'Quality of life', 'Big Poes to bring back: 2nd reward', None, 'vanilla',
           'Vanilla: the Poe collector\'s 2nd reward is not shuffled: his gold rupee after 10 Big Poes, as in '
           'the game. A number: the reward is a shuffled check, given after this many Big Poes (2 to 10, or '
           'random). To be confirmed in game.',
           kind='int', minimum=2, maximum=10, supported_ints=('vanilla',) + tuple(range(2, 11)) + ('random',),
           experimental=tuple(range(2, 10)) + ('random',), random=True, named=('vanilla',)),
    Option('fill_hardness', 'Items', 'Placement difficulty',
           (('easy', 'Easy (standard placement)', OK),
            ('medium', 'Medium (major items deeper)', OK),
            ('hard', 'Hard (major items much deeper)', OK)), 'easy',
           'How the progression items are placed. The logic is the same, so every seed stays beatable. '
           'Medium and hard place the major items first (those many locations depend on, and every '
           'item the goal needs, such as the Light Arrows) and favour locations that need many other '
           'items: they come later and the early locations hold more filler. Medium keeps the major '
           'items out of the locations that need nothing, hard out of those that need two items or '
           'fewer, whenever the logic allows it. Hard is only slightly deeper than medium. '
           'Not available for Archipelago (its own fill places the items).',
           experimental=('medium', 'hard')),
    Option('chicken_count', 'Quality of life', 'Cuccos to bring back', None, 7,
           'How many Cuccos Anju in Kakariko Village requires for her reward (vanilla: 7).',
           kind='int', minimum=0, maximum=7, supported_ints=tuple(range(1, 8))),
    # ---------------------------------------------------------------- Forging
    Option('multi_piece_forging', 'Forging', 'Multi-piece smithy forging', ((False, OK), (True, OK)), False,
           'Splits craftable gear, bag upgrades, scales, fairy spells, elemental arrows, and the Adult Bunny Hood '
           'into distinct named components forged at Medigoron and Biggoron for tiered Rupee costs.',
           kind='bool'),
    Option('forging_bag_upgrades', 'Forging', 'Forge bag capacity upgrades', ((False, OK), (True, OK)), True,
           'Splits progressive bag capacity upgrades (Tier 2 at Medigoron, Tier 3 at Biggoron) into forging components.',
           kind='bool'),
    Option('forging_scales', 'Forging', 'Forge Silver & Golden Scales', ((False, OK), (True, OK)), True,
           'Splits the Silver Scale (Medigoron) and Golden Scale (Biggoron, with swim speed) into forging components.',
           kind='bool'),
    Option('forging_core_items', 'Forging', 'Forge core progression items', ((False, OK), (True, OK)), True,
           'Splits core progression items (Slingshot, Boomerang, Bomb Bag, Bow, Hookshot/Longshot, Lens of Truth, '
           'Megaton Hammer, Mirror Shield, Iron/Hover Boots, and Adult Bunny Hood) into forging components.',
           kind='bool'),
    Option('forging_fairy_spells', 'Forging', 'Forge Great Fairy spells', ((False, OK), (True, OK)), True,
           'Splits Din\'s Fire, Farore\'s Wind (Medigoron), and Nayru\'s Love (Biggoron) into forging components.',
           kind='bool'),
    Option('forging_elemental_arrows', 'Forging', 'Socket Bow elemental gemstones', ((False, OK), (True, OK)), True,
           'Upgrades the Fairy Bow up to 3 times by socketing a single gemstone per element — Fire Gem (Medigoron), '
           'Ice Gem, and Light Gem (Biggoron) — unlocking and granting Fire, Ice, and Light Arrows.',
           kind='bool'),
    Option('forging_membership_card', 'Forging', 'Biggoron Membership Card (Claim Check)',
           ((False, OK), (True, OK)), True,
           'Keeps the vanilla Adult Trade Quest intact and repurposes Claim Check into a persistent Biggoron '
           'Membership Card required both to claim Biggoron\'s Sword and to unlock Biggoron\'s final-tier upgrades.',
           kind='bool'),
    Option('forging_cost_tier', 'Forging', 'Forging Rupee cost tier',
           (('low', 'Low', OK), ('normal', 'Normal', OK), ('high', 'High', OK)), 'normal',
           'Tiered Rupee crafting cost schedule (Medigoron lower-tier costs, Biggoron higher-tier costs).'),
]
BY_NAME = {option.name: option for option in OPTIONS}
TABS = ('Logic', 'World', 'Goal', 'Items', 'Dungeons', 'Souls', 'Quality of life')
OUT_OF_SCOPE = ('Entrance shuffle, Master Quest and multiworld: out of scope '
                'for this version, AP default values enforced (no shuffling).')


# Options added after a release, left out of the stored settings at this value: stored settings
# without the option mean it, and seeds made before the option keep their identity. A value
# may differ from the option's default (keep_minor_when_full: older seeds kept the reward, new
# settings do not): ``validate`` fills a missing option with it, presets and the interface with
# the default.
UNRECORDED = {'spiritual_stones': 'all', 'door_of_time_requirement': 'song', 'blue_fire_arrows': False,
              'fake_item_traps': 'none', 'big_poe_first_count': 5,
              'ganon_trials': 'set', 'medallion_locked_trials': False, 'shuffle_signs': False,
              'fill_hardness': 'easy', 'keep_minor_when_full': True,
              'bridge_stones': 3, 'bridge_medallions': 6, 'bridge_rewards': 9, 'bridge_tokens': MAX_GOAL_TOKENS,
              'bridge_hearts': 20, 'ganon_bosskey_stones': 3, 'ganon_bosskey_medallions': 6,
              'ganon_bosskey_rewards': 9, 'ganon_bosskey_tokens': MAX_GOAL_TOKENS, 'ganon_bosskey_hearts': 20,
              'adult_trade': 'vanilla', 'adult_trade_count': 1, 'auto_skip_cutscenes': False,
              'shuffle_npc_souls': 'off', 'shuffle_languages': 'off',
              'gossip_stall_hints': 'off', 'gossip_stall_minutes': 30,
              'gossip_stall_followup': 'half', 'gossip_stall_mask': 'none',
              'multi_piece_forging': False, 'forging_bag_upgrades': True, 'forging_scales': True,
              'forging_core_items': True, 'forging_fairy_spells': True, 'forging_elemental_arrows': True,
              'forging_membership_card': True, 'forging_cost_tier': 'normal',
              'seed_pacing': 'balanced'}


# Options that were on/off switches before: their old values still mean these choices (settings,
# seed strings, AP YAMLs), and a seed stores them the old way, so its identity stays the same.
LEGACY_VALUES = {'shuffle_boss_rewards': {False: 'vanilla', True: 'anywhere'}}
# Boss heart containers were part of the dungeon reward switch: a seed made before their own
# option shuffled them with the rewards (switch on). Missing, the option follows that switch,
# and a seed whose hearts match it does not store them (its identity stays the same).
HEARTS_FROM = ('shuffle_boss_hearts', 'shuffle_boss_rewards')
# Freestanding pieces of heart were part of the freestanding items: a seed made before their own
# option shuffled them with the rupees and hearts. Missing, the option follows that value (on when
# not vanilla), and a seed whose pieces match it does not store them (its identity stays the same).
PIECES_FROM = ('shuffle_freestanding_hearts', 'shuffle_freestanding_items')
# Biggoron's Sword was a quest reward: missing, its option follows the quest rewards switch, and a
# seed whose sword matches it does not store it (its identity stays the same).
SWORD_FROM = ('shuffle_biggoron_sword', 'shuffle_quest_rewards')


def legacy_pieces(loose):
    """The freestanding heart pieces of a seed made before their option, from its freestanding value."""
    return loose not in ('off', False, None)


def legacy_hearts(rewards):
    """The boss hearts of a seed made before their option, from its dungeon reward value."""
    return rewards is True or rewards == 'anywhere'


def from_legacy(values):
    """``values`` with old switch values turned into their choice."""
    values = dict(values)
    for name, mapping in LEGACY_VALUES.items():
        if type(values.get(name)) is bool:
            values[name] = mapping[values[name]]
    return values


def legacy_form(values):
    """``values`` with each choice that a switch had written the old way (what a seed stores)."""
    values = dict(values)
    for name, mapping in LEGACY_VALUES.items():
        back = {choice: old for old, choice in mapping.items()}
        if values.get(name) in back:
            values[name] = back[values[name]]
    return values


def boss_rewards_mode(options):
    """Where the stones and medallions go: an ``shuffle_boss_rewards`` value (an old True / False too)."""
    return from_legacy({'shuffle_boss_rewards': options.get('shuffle_boss_rewards', 'vanilla')})['shuffle_boss_rewards']


def boss_hearts_shuffled(options):
    """Boss heart containers shuffled (an option set made before their own option: the reward switch)."""
    if 'shuffle_boss_hearts' in options:
        return bool(options['shuffle_boss_hearts'])
    return legacy_hearts(options.get('shuffle_boss_rewards', False))


def biggoron_sword_shuffled(options):
    """Biggoron's Sword shuffled (an option set made before its own option: the quest rewards)."""
    sword, quest = SWORD_FROM
    if sword in options:
        return bool(options[sword])
    return bool(options.get(quest, False))


ADULT_TRADE_SHUFFLED = ('reduced', 'cucco_claim', 'shuffle')
# The adult trade sequence, first to last (the Pocket Egg stands for the egg and its cucco).
ADULT_TRADE_SEQUENCE = ('Pocket Egg', 'Cojiro', 'Odd Mushroom', 'Odd Potion', 'Poachers Saw', 'Broken Sword',
                        'Prescription', 'Eyeball Frog', 'Eyedrops', 'Claim Check')


def counted_trade_item(count):
    """The trade item Vanilla Reduced shuffles: the ``count``-th from the end (1: Claim Check)."""
    if not 1 <= count <= len(ADULT_TRADE_SEQUENCE):
        raise ValueError(f'Adult trade count out of range: {count}')
    return ADULT_TRADE_SEQUENCE[-count]


def adult_trade_items(options):
    """The adult trade items the pool gets (Anju's check holds a random item): none when vanilla."""
    mode = options.get('adult_trade', 'vanilla')
    if mode == 'reduced':
        return [counted_trade_item(int(options.get('adult_trade_count', 1)))]
    if mode == 'cucco_claim':
        return ['Pocket Cucco', 'Claim Check']
    return []


def freestanding_hearts_shuffled(options):
    """Freestanding pieces of heart shuffled (an option set made before their own option: the
    freestanding items value)."""
    pieces, loose = PIECES_FROM
    if pieces in options:
        return bool(options[pieces])
    return legacy_pieces(options.get(loose, 'off'))


def recorded(values):
    """``values`` without the options at their unrecorded value: what a seed stores and hashes."""
    stored = legacy_form(values)
    hearts, rewards = HEARTS_FROM
    if hearts in stored and stored[hearts] == legacy_hearts(stored.get(rewards, False)):
        del stored[hearts]
    pieces, loose = PIECES_FROM
    if pieces in stored and stored[pieces] == legacy_pieces(stored.get(loose, 'off')):
        del stored[pieces]
    sword, quest = SWORD_FROM
    if sword in stored and stored[sword] == bool(stored.get(quest, False)):
        del stored[sword]
    # Keep an active 98-token goal explicit, as it was before 98 became the
    # default, so old seeds at that threshold keep their identity.
    return {name: value for name, value in stored.items()
            if UNRECORDED.get(name) != value
            or (name in TOKEN_GOAL_MODES and stored.get(TOKEN_GOAL_MODES[name]) == 'tokens')}


def stored_value(values, name):
    """Option ``name`` in stored settings (``recorded``, so it may be missing)."""
    return values.get(name, UNRECORDED.get(name, BY_NAME[name].default))


def escape_requirement(values):
    """Independent escape choice; linked older seeds retain their original rules."""
    value = stored_value(values, 'spiritual_stones')
    return stored_value(values, 'door_of_time_requirement') if value == 'door' else value


def stored_defaults():
    """What stored settings mean by a missing option: :func:`defaults`, but for the options
    added after a release, at their ``UNRECORDED`` value (what seeds did before them)."""
    stored = dict(defaults(), **UNRECORDED)
    del stored[HEARTS_FROM[0]]   # missing: from the dungeon reward value (validate)
    del stored[PIECES_FROM[0]]   # missing: the freestanding items value (validate)
    del stored[SWORD_FROM[0]]    # missing: the quest rewards value (validate)
    return stored


def defaults():
    return {option.name: (dict(option.default) if isinstance(option.default, dict) else option.default)
            for option in OPTIONS}


def parse_items(text):
    """``"Hover Boots, Progressive Hookshot x2"`` → ``{'Hover Boots': 1, 'Progressive Hookshot': 2}``."""
    import re
    result = {}
    for part in (p.strip() for p in str(text).replace(';', ',').split(',')):
        if not part:
            continue
        match = re.fullmatch(r'(.+?)\s*(?:[x×*]\s*(\d+))?', part, re.IGNORECASE)
        name, count = match.group(1).strip(), int(match.group(2) or 1)
        canonical = next((i for i in STARTABLE_ITEMS if i.casefold() == name.casefold()), None)
        if canonical is None:
            raise ValueError(f'Unknown or unavailable starting item: {name}')
        result[canonical] = result.get(canonical, 0) + count
    return result


def format_items(items):
    return ', '.join(name if count == 1 else f'{name} x{count}' for name, count in sorted(items.items()))


def validate(values, supported_only=False):
    if not isinstance(values, dict):
        raise ValueError('Invalid full randomizer options.')
    values = dict(values)
    # 'Random' was a separate switch for an hour (01/12): now a value of the count.
    for switch, count in (('big_poe_first_random', 'big_poe_first_count'), ('big_poe_random', 'big_poe_count')):
        if values.pop(switch, False) is True:
            values[count] = 'random'
    # Drop retired no-op / superseded keys silently so saved drafts stay valid.
    for retired in ('chest_matching', 'progressive_order', 'progressive_strict'):
        values.pop(retired, None)
    if values.get('spiritual_stones') == 'door':
        values['spiritual_stones'] = 'all'
    unknown = set(values) - set(BY_NAME)
    if unknown:
        raise ValueError('Unknown options: ' + ', '.join(sorted(unknown)))
    result = stored_defaults()
    result.update(from_legacy(values))
    for count, mode in TOKEN_GOAL_MODES.items():
        if type(result[count]) is int and result[count] in (99, 100):
            if result[mode] == 'tokens':
                raise ValueError(f'{BY_NAME[count].label}: {result[count]} is not reachable in the remake; '
                                 f'choose at most {MAX_GOAL_TOKENS}.')
            # The old YAML exporter and older local settings may carry an
            # unreachable count on an inactive goal.
            result[count] = MAX_GOAL_TOKENS
    if HEARTS_FROM[0] not in values:
        result[HEARTS_FROM[0]] = legacy_hearts(values.get(HEARTS_FROM[1], False))
    if PIECES_FROM[0] not in values:
        result[PIECES_FROM[0]] = legacy_pieces(result[PIECES_FROM[1]])
    if SWORD_FROM[0] not in values:
        result[SWORD_FROM[0]] = bool(result[SWORD_FROM[1]])
    if 'big_poe_first_count' not in values and type(result['big_poe_count']) is int:
        # Settings from before the 1st reward (01/12): keep it below the 2nd.
        result['big_poe_count'] = max(2, result['big_poe_count'])
        result['big_poe_first_count'] = min(result['big_poe_first_count'], result['big_poe_count'] - 1)
    for name, value in result.items():
        option = BY_NAME[name]
        if option.kind == 'list':
            if (not isinstance(value, (list, tuple)) or len(set(value)) != len(value)
                    or not set(value) <= set(option.allowed())):
                raise ValueError(f'{name}: unknown or duplicate value.')
            result[name] = tuple(v for v in option.allowed() if v in value)
        elif option.kind == 'items':
            if (not isinstance(value, dict) or any(item not in STARTABLE_ITEMS for item in value)
                    or any(type(n) is not int or not 1 <= n <= MAX_START_COUNT for n in value.values())):
                raise ValueError(f'{name}: unknown item or invalid count.')
            result[name] = dict(sorted(value.items()))
        elif option.kind == 'bool':
            if type(value) is not bool:
                raise ValueError(f'{name} must be a boolean.')
        elif option.kind == 'int':
            if (option.random and value == 'random') or value in option.named:
                pass
            elif type(value) is not int or not option.minimum <= value <= option.maximum:
                raise ValueError(f'{name} must be an integer between {option.minimum} and {option.maximum}.')
        elif value not in option.allowed():
            raise ValueError(f'Unknown value for {name}: {value!r}')
        if supported_only and not option.supported(value):
            raise ValueError(f'{option.label} = {value!r}: {option.reason(value)}')
    if ('random' not in (result['big_poe_count'], result['big_poe_first_count'])
            and big_poe_second(result) <= result['big_poe_first_count']):
        raise ValueError('Big Poes to bring back: the 2nd reward must ask for more Big Poes than the 1st.')
    if result['starting_age'] == 'adult':
        result['open_door_of_time'] = True   # the adult starts beyond the door: it stands open
    if supported_only:
        moved = result['shuffle_smallkeys'] not in ('vanilla', 'remove')
        if moved and result['key_rings'] == 'off':
            raise ValueError('Small keys out of their place: set "Key rings" (remake keys are generic).')
        if result['key_rings'] != 'off' and not moved:
            raise ValueError('Key rings: choose where the small keys go (not "Vanilla").')
        if result['key_rings'] == 'choose' and not result['key_rings_list']:
            raise ValueError('Key rings: choose at least one dungeon.')
    return result


def experimental_choices(values):
    return sorted(f'{BY_NAME[n].label} = {v}' for n, v in values.items() if v in BY_NAME[n].experimental)


PRESETS = {
    'ap_defaults': {'label': 'AP glitchless — defaults', 'values': {}},
    'everything': {'label': 'Everything shuffled (available values)', 'values': {
        'shuffle_chests': True, 'shuffle_kokiri_sword': True, 'shuffle_remake_items': True,
        'shuffle_mapcompass': 'dungeon', 'shuffle_smallkeys': 'keysanity', 'key_rings': 'all', 'shuffle_bosskeys': 'keysanity',
        'shuffle_enemy_spawns': 'all',
        'tokensanity': 'all', 'shopsanity': '4', 'shuffle_freestanding_items': 'all', 'shuffle_freestanding_hearts': True,
        'shuffle_child_trade': 'shuffle', 'adult_trade': 'shuffle', 'shuffle_biggoron_sword': True,
        'shuffle_npc_gifts': True,
        'shuffle_boss_rewards': 'anywhere', 'shuffle_boss_hearts': True, 'shuffle_great_fairies': True,
        'shuffle_quest_rewards': True,
        'shuffle_master_sword': True, 'shuffle_gerudo_card': True,
        'shuffle_song_items': 'everywhere', 'blue_fire_arrows': True,
        'shuffle_pots': 'all', 'shuffle_crates': 'all', 'shuffle_beehives': True, 'shuffle_bushes': True,
        'shuffle_rocks': True, 'shuffle_trees': True, 'shuffle_signs': True, 'shuffle_scrubs': 'low', 'shuffle_cows': True}},
    'prudent': {'label': 'Prudent (chests except keys, no souls)', 'values': {
        'shuffle_chests': True, 'shuffle_kokiri_sword': False, 'shuffle_mapcompass': 'vanilla',
        'shuffle_smallkeys': 'vanilla', 'shuffle_bosskeys': 'vanilla', 'shuffle_enemy_spawns': 'off'}},
}


def preset(name):
    values = defaults()
    values.update(PRESETS[name]['values'])
    return values


def from_ap_yaml(text):
    """Import the options of an AP YAML. Returns (values, ignored_messages).

    Reads an ``OoT Remake`` YAML (game section ``OoT Remake``, application-only
    options under ``OoT Remake application``) or an original Ocarina of Time one
    (section ``Ocarina of Time``, remake extras under ``OoT Remake``).
    """
    try:
        import yaml
    except ImportError as error:
        raise ValueError('PyYAML is needed to import an Archipelago YAML.') from error
    document = yaml.safe_load(text)
    if not isinstance(document, dict):
        raise ValueError('Invalid Archipelago YAML.')
    original = document.get('Ocarina of Time') or document.get('oot')
    remake = document.get(AP_GAME)
    if isinstance(remake, dict) and (document.get('game') == AP_GAME or not isinstance(original, dict)):
        section, extra = remake, document.get(AP_APP_SECTION)
    elif isinstance(original, dict):
        section, extra = original, remake
    else:
        raise ValueError(f'"{AP_GAME}" section missing from the YAML.')
    values, ignored = defaults(), []
    items = list(section.items()) + (list(extra.items()) if isinstance(extra, dict) else [])
    obsolete_counts = {}
    for key, raw in items:
        if key == 'open_forest':
            if section is not remake:
                ignored.append('open_forest: set by "Open the way" in the setup')
            continue
        if raw == 'randomized' and key in BY_NAME and 'random' in BY_NAME[key].allowed():
            raw = 'random'  # Archipelago's name of the remake's own random value
        if key == 'start_inventory':
            key = 'start_inventory_from_pool'
        if key not in BY_NAME:
            ignored.append(f'{key}: option not carried over in this version')
            continue
        if BY_NAME[key].kind == 'list':
            raw = list(raw) if isinstance(raw, (list, tuple, set, dict)) else []
            kept = [v for v in raw if v in BY_NAME[key].allowed()]
            ignored.extend(f'{key}: unknown dungeon {v!r}' for v in raw if v not in kept)
            values[key] = tuple(v for v in BY_NAME[key].allowed() if v in kept)
            continue
        if BY_NAME[key].kind == 'items':
            kept = {}
            for item, count in (raw or {}).items() if isinstance(raw, dict) else ():
                if item in STARTABLE_ITEMS and type(count) is int and 1 <= count <= MAX_START_COUNT:
                    kept[item] = kept.get(item, 0) + count
                else:
                    ignored.append(f'{key}: {item} not available as a starting item')
            values[key] = dict(sorted(kept.items()))
            continue
        if isinstance(raw, dict):
            weighted = [(k, w) for k, w in raw.items() if isinstance(w, (int, float)) and w > 0]
            if len(weighted) != 1:
                ignored.append(f'{key}: several weighted values not supported')
                continue
            raw = weighted[0][0]
        option = BY_NAME[key]
        if option.kind == 'bool':
            raw = raw if isinstance(raw, bool) else str(raw).lower() in ('true', 'on', '1')
        elif option.kind == 'int' and option.random and str(raw).lower() in ('random', 'randomized'):
            raw = 'random'
        elif option.kind == 'int' and str(raw).lower() in option.named:
            raw = str(raw).lower()
        elif option.kind == 'int':
            try:
                raw = int(raw)
            except (TypeError, ValueError):
                ignored.append(f'{key}: integer expected')
                continue
        elif key == 'logic_tricks':
            raw = 'none' if not raw else 'custom'
        elif key in LEGACY_VALUES and (isinstance(raw, bool) or str(raw).lower() in ('true', 'false')):
            raw = LEGACY_VALUES[key][raw if isinstance(raw, bool) else str(raw).lower() == 'true']
        elif isinstance(raw, bool):
            # YAML 1.1 reads ``off``/``on`` as booleans.
            raw = 'off' if raw is False else 'on'
        elif isinstance(raw, int):
            raw = str(raw)
        if key in TOKEN_GOAL_MODES and type(raw) is int and raw in (99, 100):
            obsolete_counts[key] = raw
            continue
        if raw not in option.allowed():
            ignored.append(f'{key}: unknown value {raw!r}')
            continue
        values[key] = raw
        if not option.supported(raw):
            ignored.append(f'{key} = {raw!r}: {option.reason(raw)}')
    for key, raw in obsolete_counts.items():
        if values[TOKEN_GOAL_MODES[key]] == 'tokens':
            ignored.append(f'{key}: {raw} is not reachable in the remake; choose at most {MAX_GOAL_TOKENS}')
    return values, ignored


REMAKE_ONLY = ('shuffle_chests', 'shuffle_remake_items',
               'shuffle_enemy_spawns', 'shuffle_npc_souls', 'shuffle_languages',
               'shuffle_npc_gifts', 'shuffle_bushes', 'shuffle_rocks', 'shuffle_trees', 'shuffle_signs',
               'shuffle_boss_rewards', 'shuffle_boss_hearts', 'shuffle_freestanding_hearts', 'shuffle_great_fairies',
               'shuffle_quest_rewards', 'adult_trade', 'adult_trade_count', 'shuffle_biggoron_sword',
               'gossip_stall_hints', 'gossip_stall_minutes', 'gossip_stall_followup', 'gossip_stall_mask',
               'multi_piece_forging', 'forging_bag_upgrades', 'forging_scales', 'forging_core_items',
               'forging_fairy_spells', 'forging_elemental_arrows', 'forging_membership_card',
               'forging_cost_tier', 'seed_pacing')


STANDALONE_FORGING_OVERRIDES = {
    'multi_piece_forging': True,
    'shuffle_chests': False,
    'shuffle_npc_gifts': False,
    'shuffle_great_fairies': False,
    'shuffle_quest_rewards': False,
    'shuffle_boss_rewards': 'vanilla',
    'shuffle_boss_hearts': False,
    'shuffle_freestanding_hearts': False,
    'adult_trade': 'vanilla',
    'shuffle_biggoron_sword': False,
    'tokensanity': 'off',
    'shopsanity': 'off',
    'shuffle_scrubs': 'off',
    'shuffle_cows': False,
    'shuffle_freestanding_items': 'off',
    'shuffle_pots': 'off',
    'shuffle_crates': 'off',
    'shuffle_beehives': False,
    'shuffle_bushes': False,
    'shuffle_rocks': False,
    'shuffle_trees': False,
    'shuffle_signs': False,
    'shuffle_mapcompass': 'vanilla',
    'shuffle_smallkeys': 'vanilla',
    'key_rings': 'off',
    'shuffle_bosskeys': 'vanilla',
    'shuffle_enemy_spawns': 'off',
    'shuffle_npc_souls': 'off',
    'shuffle_languages': 'off',
}


def is_standalone_forging(options):
    """True when Multi-Piece Forging runs standalone with chest shuffling disabled."""
    return bool(options.get('multi_piece_forging')) and not options.get('shuffle_chests', True)


def standalone_forging_overrides():
    """Return a fresh dict of option overrides for Standalone Forging mode."""
    return dict(STANDALONE_FORGING_OVERRIDES)


AP_GAME = 'OoT Remake'
AP_APP_SECTION = 'OoT Remake application'


# Randomization tab: each category checkbox drives these complete-mode options
# ((option, value when checked, value when unchecked), …). Categories absent
# here have no proven adapter and stay greyed in complete mode.
CATEGORY_OPTIONS = {
    # Boss heart containers and freestanding heart pieces go with the chests (on by default too).
    'world_chests': (('shuffle_chests', True, False), ('shuffle_boss_hearts', True, False),
                     ('shuffle_freestanding_hearts', True, False)),
    'pots': (('shuffle_pots', 'all', 'off'),),
    'bushes': (('shuffle_bushes', True, False),),
    'crates': (('shuffle_crates', 'all', 'off'),),
    'rocks': (('shuffle_rocks', True, False),),
    'trees': (('shuffle_trees', True, False),),
    'signs': (('shuffle_signs', True, False),),
    'beehives': (('shuffle_beehives', True, False),),
    'npc_gifts': (('shuffle_npc_gifts', True, False),),
    'trades': (('shuffle_child_trade', 'shuffle', 'vanilla'), ('adult_trade', 'shuffle', 'vanilla')),
    'minigames': (('shuffle_npc_gifts', True, False),),
    'quest_rewards': (('shuffle_quest_rewards', True, False),),
    'boss_rewards': (('shuffle_boss_rewards', 'anywhere', 'vanilla'),),
    'fairies': (('shuffle_great_fairies', True, False),),
    'skulltulas': (('tokensanity', 'all', 'off'),),
    'shops': (('shopsanity', '4', 'off'),),
    'loose_items': (('shuffle_freestanding_items', 'all', 'off'),),
    'dungeon_items': (('shuffle_mapcompass', 'dungeon', 'vanilla'), ('shuffle_bosskeys', 'dungeon', 'vanilla')),
    'scrubs': (('shuffle_scrubs', 'low', 'off'),),
    'cows': (('shuffle_cows', True, False),),
}


def category_checked(values, category):
    return any(values[option] != off for option, _, off in CATEGORY_OPTIONS[category])


def set_category(values, category, checked):
    """Return a copy of ``values`` with the options of ``category`` switched."""
    result = dict(values)
    for option, on, off in CATEGORY_OPTIONS[category]:
        result[option] = on if checked else off
    return result


BIG_POE_VANILLA_SECOND = 10


def big_poe_second(options):
    """The 2nd reward's count as a number: ``'vanilla'`` (the reward not shuffled) asks for 10."""
    value = options.get('big_poe_count', BIG_POE_VANILLA_SECOND)
    return BIG_POE_VANILLA_SECOND if value == 'vanilla' else value


def big_poe_second_shuffled(options):
    """False when the Poe collector's 2nd reward keeps its vanilla gold rupee (``'vanilla'``)."""
    return options.get('big_poe_count', BIG_POE_VANILLA_SECOND) != 'vanilla'


def big_poe_counts(options, seed_key):
    """``(1st reward, 2nd reward)``: the Big Poe counts of a seed, a ``'random'`` one drawn from
    ``seed_key`` (always the same for a seed). 1 <= 1st < 2nd <= 10."""
    import hashlib
    import random
    first, second = options.get('big_poe_first_count', 5), big_poe_second(options)
    if 'random' not in (first, second):
        return first, second
    rng = random.Random(hashlib.sha256((seed_key + '\0big-poes-v1').encode('utf-8')).digest())
    if first == 'random' and second == 'random':
        first = rng.randint(1, 9)
        return first, rng.randint(first + 1, 10)
    if first == 'random':
        return rng.randint(1, second - 1), second
    return first, rng.randint(first + 1, 10)


# Counted goals of the bridge and of Ganon's Boss Key: mode -> (bridge option, key option, maximum).
GOAL_COUNTS = {'stones': ('bridge_stones', 'ganon_bosskey_stones', 3),
               'medallions': ('bridge_medallions', 'ganon_bosskey_medallions', 6),
               'dungeons': ('bridge_rewards', 'ganon_bosskey_rewards', 9),
               'tokens': ('bridge_tokens', 'ganon_bosskey_tokens', MAX_GOAL_TOKENS),
               'hearts': ('bridge_hearts', 'ganon_bosskey_hearts', 20)}
# Ganon's Boss Key modes giving the key on a counted goal (the others place it).
GANON_KEY_GOALS = tuple(GOAL_COUNTS)
# Ganon's Boss Key modes shuffling the key itself (a check holds it).
GANON_KEY_PLACED = ('dungeon', 'overworld', 'any_dungeon', 'keysanity')


def bridge_requirement(options, seed_key):
    """``(mode, count)`` of the rainbow bridge, a ``'random'`` mode or count drawn from ``seed_key``
    (always the same for a seed). ``count`` is None for the vanilla bridge."""
    import hashlib
    import random
    mode = options.get('bridge', 'vanilla')
    rng = random.Random(hashlib.sha256((seed_key + '\0bridge-v1').encode('utf-8')).digest())
    if mode == 'random':
        mode = rng.choice(sorted(GOAL_COUNTS))
        return mode, rng.randint(1, GOAL_COUNTS[mode][2])
    if mode not in GOAL_COUNTS:
        return mode, None
    name, _, top = GOAL_COUNTS[mode]
    count = options.get(name, top)
    return mode, (rng.randint(1, top) if count == 'random' else count)


def drawn_bridge(options):
    """The bridge of drawn options (:func:`with_drawn`): ``'vanilla'`` or ``(mode, count)``."""
    mode = options.get('bridge', 'vanilla')
    if mode in GOAL_COUNTS:
        name, _, top = GOAL_COUNTS[mode]
        return mode, options.get(name, top)
    return mode


def ganon_key_requirement(options):
    """``(mode, count)`` giving Ganon's Boss Key, or None when the key is placed (vanilla included)."""
    mode = options.get('shuffle_ganon_bosskey', 'vanilla')
    if mode not in GANON_KEY_GOALS:
        return None
    _, name, top = GOAL_COUNTS[mode]
    return mode, options.get(name, top)


def with_drawn(options, seed_key):
    """``options`` with the seed's drawn values (Big Poe counts, random bridge) in place of ``'random'``."""
    first, second = big_poe_counts(options, seed_key)
    # A vanilla 2nd reward stays 'vanilla' (not shuffled; full_randomizer reads it after this).
    result = dict(options, big_poe_first_count=first,
                  big_poe_count='vanilla' if options.get('big_poe_count') == 'vanilla' else second)
    mode, count = bridge_requirement(options, seed_key)
    result['bridge'] = mode
    if count is not None:
        result[GOAL_COUNTS[mode][0]] = count
    for name, _, top in GOAL_COUNTS.values():   # random counts of the other modes: unused, the maximum
        if result.get(name) == 'random':
            result[name] = top
    return result


def with_big_poe_counts(options, seed_key):
    """``options`` with the seed's Big Poe counts in place of ``'random'``."""
    return with_drawn(options, seed_key)


def ap_settings(options, open_forest):
    """Settings of the AP rules (``logic.rules.Logic``) for remake options ``options``."""
    values = {name: options[name] for name in ('open_kakariko', 'open_door_of_time', 'door_of_time_requirement', 'zora_fountain',
                                               'spiritual_stones', 'gerudo_fortress', 'open_gerudo_valley_bridge',
                                               'starting_age', 'bridge', 'trials',
                                               'shuffle_ganon_bosskey', 'big_poe_count', 'big_poe_first_count', 'chicken_count',
                                               'free_scarecrow', 'shuffle_child_trade', 'logic_rules',
                                               'shuffle_master_sword', 'shuffle_gerudo_card',
                                               'logic_no_night_tokens_without_suns_song',
                                               'skip_child_zelda')}
    values['open_forest'] = 'closed_deku' if open_forest else 'closed'
    # The rules count Big Poes: a 2nd reward left vanilla still asks for its 10.
    values['big_poe_count'] = big_poe_second(options)
    # Counted bridge / Ganon's Boss Key goals: absent at the maximum (the AP default), so the
    # logic settings of the seeds made before them stay the same.
    for names in GOAL_COUNTS.values():
        for name in names[:2]:
            if options.get(name, names[2]) != names[2]:
                values[name] = options[name]
    # The upstream rules still default to 100. Only change the token threshold
    # when relevant, so other seeds retain their original logic settings.
    for count, mode in TOKEN_GOAL_MODES.items():
        if options[mode] == 'tokens':
            values[count] = options.get(count, MAX_GOAL_TOKENS)
    if options.get('blue_fire_arrows'):
        values['blue_fire_arrows'] = True
    if options.get('adult_trade', 'vanilla') in ADULT_TRADE_SHUFFLED:
        # A shuffled trade item never spoils (patching/trade_quest.py); absent when vanilla.
        values['disable_trade_revert'] = True
    if options.get('medallion_locked_trials'):
        values['medallion_locked_trials'] = True   # absent when off: the logic settings stay as before
    # Which trials remain is drawn from the seed key (full_randomizer.required_trials), not here.
    # AP rules' ``keysanity``: false lets one Fire Temple door open without its key
    # ("Fire Temple Lower Locked Door": (Small Key, 8) or not keysanity), OoTR's
    # "a vanilla key may sit behind its own door". Shuffled small keys are key rings
    # here (one item, every key at once): the ring itself could go behind that door
    # (Discord 16/11: Fire Temple ring on Volvagia, boss key chest past the door).
    values['keysanity'] = options.get('shuffle_smallkeys', 'vanilla') != 'vanilla'
    return values
