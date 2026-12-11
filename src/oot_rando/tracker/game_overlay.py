"""In-game HUD: a transparent window glued to Hookshot's game window, movable with the mouse.

Hookshot keeps the pad and the sound while the window in front of it is a tool or
no-activate window (host/nn_hid.c game_in_front), and its fullscreen is a borderless
window: a topmost layered window therefore stays visible in both modes without
taking the input.

overlay_model() is pure (testable anywhere); GameHud is Windows-only.
"""
import ctypes
import json
import os
try:
    import tkinter as tk
except ImportError:
    tk = None
from pathlib import Path
from oot_rando.catalog import forging
from oot_rando.paths import resource, state_dir

# (AP item, abbreviation, label, levels shown, colour when owned)
# Rows:
#   0..1: Base Equipment & Action Items (always shown)
#   2:    Upgrades & Passes (toggleable via 'upgrades')
#   3:    Great Fairy Rewards (toggleable via 'fairy_rewards')
#   4:    Dungeon Rewards — Stones & Medallions (toggleable via 'rewards')
EQUIPMENT, ITEMS, MAGIC = '#5f84b0', '#a9814a', '#8466b0'
GRID = [
    [('Kokiri Sword', 'KS', 'Kokiri Sword', 1, EQUIPMENT), ('Biggoron Sword', 'BS', 'Biggoron\'s Sword', 1, EQUIPMENT),
     ('Deku Shield', 'DS', 'Deku Shield', 1, EQUIPMENT), ('Hylian Shield', 'HS', 'Hylian Shield', 1, EQUIPMENT),
     ('Mirror Shield', 'MS', 'Mirror Shield', 1, EQUIPMENT), ('Iron Boots', 'IB', 'Iron Boots', 1, EQUIPMENT),
     ('Hover Boots', 'HB', 'Hover Boots', 1, EQUIPMENT), ('Slingshot', 'Sl', 'Slingshot', 3, ITEMS),
     ('Boomerang', 'Bm', 'Boomerang', 1, ITEMS), ('Bottle', 'Bt', 'Bottle', 5, ITEMS)],
    [('Bow', 'Bow', 'Bow', 3, ITEMS), ('Fire Arrows', 'FA', 'Fire Arrows', 1, MAGIC),
     ('Ice Arrows', 'IA', 'Ice Arrows', 1, MAGIC), ('Light Arrows', 'LA', 'Light Arrows', 1, MAGIC),
     ('Bomb Bag', 'Bo', 'Bomb Bag', 3, ITEMS), ('Progressive Hookshot', 'Hk', 'Hookshot', 2, ITEMS),
     ('Megaton Hammer', 'MH', 'Megaton Hammer', 1, ITEMS), ('Lens of Truth', 'LT', 'Goggles of Truth', 1, MAGIC),
     ('Ocarina', 'Oc', 'Ocarina', 2, ITEMS)],
    [('Progressive Strength Upgrade', 'St', 'Strength', 3, EQUIPMENT), ('Progressive Scale', 'Sc', 'Scale', 2, EQUIPMENT),
     ('Progressive Wallet', 'Wa', 'Wallet', 2, '#48c774'), ('Zeldas Letter', 'ZL', 'Zelda\'s Letter', 1, ITEMS),
     ('Stone of Agony', 'SA', 'Echo Gem', 1, ITEMS), ('Gerudo Membership Card', 'GC', 'Gerudo Card', 1, '#de9331')],
    [('Magic Meter', 'Mg', 'Magic', 2, MAGIC), ('Double Defense', 'DD', '2x Defense', 1, '#e35d6a'),
     ('Dins Fire', 'Din', 'Din\'s Fire', 1, '#d45538'), ('Farores Wind', 'Far', 'Farore\'s Wind', 1, '#46b34f'),
     ('Nayrus Love', 'Nay', 'Nayru\'s Love', 1, '#3b86e0')],
    [('Kokiri Emerald', 'KE', 'Kokiri Emerald', 1, '#3c9a5c'), ('Goron Ruby', 'GR', 'Goron Ruby', 1, '#b8463c'),
     ('Zora Sapphire', 'ZS', 'Zora Sapphire', 1, '#3c6fb8'), ('Forest Medallion', 'Fo', 'Forest Medallion', 1, '#3c8f4a'),
     ('Fire Medallion', 'Fi', 'Fire Medallion', 1, '#b8553a'), ('Water Medallion', 'Wa', 'Water Medallion', 1, '#3a74b8'),
     ('Spirit Medallion', 'Sp', 'Spirit Medallion', 1, '#b8923a'), ('Shadow Medallion', 'Sh', 'Shadow Medallion', 1, '#744ca0'),
     ('Light Medallion', 'Li', 'Light Medallion', 1, '#b8a83e')],
]
# Game icons per level (RomFS UI/Tex/Icon/<name>.bntx.zs), extracted locally by icon_extract.py.
# Level 0 (missing) shows the first one, greyed. Stones and medallions have no 2D icon in the
# game (its menu shows models): they are drawn as shapes.
ICONS = {
    'Kokiri Sword': ['Weapon_Sword_Kokiri'], 'Biggoron Sword': ['Weapon_Sword_Biggoron'],
    'Deku Shield': ['Weapon_Shield_Deku'], 'Hylian Shield': ['Weapon_Shield_Hylian'],
    'Mirror Shield': ['Weapon_Shield_Mirror'], 'Iron Boots': ['Armor_Adult_HeavyBoot'],
    'Hover Boots': ['Armor_Adult_HoverBoot'],
    'Progressive Strength Upgrade': ['Armor_Child_Gauntlet_Goron', 'Armor_Adult_Gauntlet_Silver', 'Armor_Adult_Gauntlet_Gold'],
    'Progressive Scale': ['Item_Scale_Silver', 'Item_Scale_Gold'],
    'Progressive Wallet': ['Item_Wallet_Medium', 'Item_Wallet_Large'],
    'Slingshot': ['Weapon_Range_SlingShot', 'Item_BulletBag_Medium', 'Item_BulletBag_Large'],
    'Bow': ['Weapon_Range_Bow', 'Item_Quiver_Medium', 'Item_Quiver_Large'],
    'Bomb Bag': ['Item_BombBag_Small', 'Item_BombBag_Medium', 'Item_BombBag_Large'],
    'Progressive Hookshot': ['Item_Hookshot', 'Item_Longshot'], 'Boomerang': ['Item_Boomerang'],
    'Megaton Hammer': ['Item_Hammer'], 'Lens of Truth': ['Armor_GlassTruth'],
    'Ocarina': ['Item_Ocarina_Fairy', 'Item_Ocarina_Time'], 'Bottle': ['Item_Bottle'],
    'Magic Meter': ['Item_FairyBless_MP', 'Item_FairyBless_MPDouble'], 'Double Defense': ['Item_FairyBless_DefenseDouble'],
    'Dins Fire': ['Item_DinFire'],
    'Farores Wind': ['Item_FaroreWind'], 'Nayrus Love': ['Item_NayruLove'], 'Fire Arrows': ['Item_Arrow_Fire'],
    'Ice Arrows': ['Item_Arrow_Ice'], 'Light Arrows': ['Item_Arrow_Light'], 'Zeldas Letter': ['Item_ZeldaLetter'],
    'Rutos Letter': ['Item_Bottle_Letter'],
    'Stone of Agony': ['Item_AgonyStone'],
    'Gerudo Membership Card': ['Item_Token_Gerudo'],
    'Kokiri Emerald': ['Stone_Emerald'], 'Goron Ruby': ['Stone_Ruby'], 'Zora Sapphire': ['Stone_Sapphire'],
    'Light Medallion': ['Medal_Light'], 'Forest Medallion': ['Medal_Forest'], 'Fire Medallion': ['Medal_Fire'],
    'Water Medallion': ['Medal_Water'], 'Spirit Medallion': ['Medal_Spirit'], 'Shadow Medallion': ['Medal_Shadow'],
}
BUNDLED_ICONS = frozenset((
    'Stone_Emerald', 'Stone_Ruby', 'Stone_Sapphire',
    'Medal_Light', 'Medal_Forest', 'Medal_Fire',
    'Medal_Water', 'Medal_Spirit', 'Medal_Shadow',
))
# Dungeon keys row: one cell per dungeon (tracker label -> abbreviation).
KEY_ABBR = {
    'Deku Tree': 'DT', 'Dodongos Cavern': 'DC', "Dodongo's Cavern": 'DC',
    'Jabu Jabus Belly': 'JB', "Jabu-Jabu's Belly": 'JB',
    'Forest Temple': 'FO', 'Fire Temple': 'FI', 'Water Temple': 'WA',
    'Shadow Temple': 'SH', 'Spirit Temple': 'SP', 'Bottom of the Well': 'BW',
    'Ice Cavern': 'IC', 'Gerudo Training Ground': 'GTG',
    'Ganons Castle': 'GC', "Ganon's Castle": 'GC',
}
SMALL_KEY_ICON = 'Item_Dungeon_SmallKey'
BOSS_KEY_ICON = 'Item_Dungeon_BossKey'
MAP_ICON = 'Item_Dungeon_Map'
COMPASS_ICON = 'Item_Dungeon_Compass'
SONG_ROWS = [
    [('Zeldas Lullaby', 'ZL', 'Song_Lullaby', '#d8c448'),
     ('Eponas Song', 'Ep', 'Song_Epona', '#d67b38'),
     ('Sarias Song', 'Sa', 'Song_Saria', '#46b34f'),
     ('Suns Song', 'Su', 'Song_Sun', '#e0a938'),
     ('Song of Time', 'SoT', 'Song_Time', '#5ca8d6'),
     ('Song of Storms', 'SoS', 'Song_Storms', '#8e9aa6')],
    [('Minuet of Forest', 'Min', 'Song_Minuet', '#46b34f'),
     ('Bolero of Fire', 'Bol', 'Song_Bolero', '#d45538'),
     ('Serenade of Water', 'Ser', 'Song_Serenade', '#3b7ed6'),
     ('Requiem of Spirit', 'Req', 'Song_Requiem', '#d99436'),
     ('Nocturne of Shadow', 'Noc', 'Song_Nocturne', '#8c56c4'),
     ('Prelude of Light', 'Pre', 'Song_Prelude', '#d8c448')],
    [('Scarecrows Song', 'Sc', 'Song_Scarecrow', '#e3d8bf')],
]
SHAPES = {'Kokiri Emerald': 'stone', 'Goron Ruby': 'stone', 'Zora Sapphire': 'stone'}   # others in row 4: medallions
ICON_SIZE = 128   # cached PNG size; scaled down per cell


def icon_name(item, level):
    names = ICONS.get(item)
    if not names:
        return None
    return names[min(max(level, 1), len(names)) - 1]


FORGING_ROMFS_ICONS = (
    'Item_ClaimCheck',
    'Weapon_Range_Bow',
    'Weapon_Range_SlingShot',
    'Item_StickBag_Medium',
    'Item_StickBag_Large',
    'Item_NutBag_Medium',
    'Item_NutBag_Large',
    'Armor_Child_Mask_Bunny',
    'Item_Wallet_Small',
)

SMITHY_ICONS = {
    'medigoron': 'Forge_Medigoron',
    'biggoron': 'Forge_Biggoron',
}

MEMBERSHIP_CARD_ICONS = ('Item_ClaimCheck', 'Forge_MembershipCard')

RECIPE_ICONS = {
    'bomb_bag_1': ('Item_BombBag_Small', 'Forge_HidePouch'),
    'bomb_bag_2': ('Item_BombBag_Medium', 'Forge_HidePouch'),
    'bomb_bag_3': ('Item_BombBag_Large', 'Forge_BlastPowder'),
    'bow_1': ('Weapon_Range_Bow', 'Forge_BowStave'),
    'bow_2': ('Item_Quiver_Medium', 'Forge_QuiverTube'),
    'bow_3': ('Item_Quiver_Large', 'Forge_ForestLeather'),
    'slingshot_1': ('Weapon_Range_SlingShot', 'Forge_SlingshotYoke'),
    'slingshot_2': ('Item_BulletBag_Medium', 'Forge_WovenSack'),
    'slingshot_3': ('Item_BulletBag_Large', 'Forge_GoldScalePlate'),
    'stick_2': ('Item_StickBag_Medium', 'Forge_SlingshotYoke'),
    'stick_3': ('Item_StickBag_Large', 'Forge_IronwoodHaft'),
    'nut_2': ('Item_NutBag_Medium', 'Forge_WovenSack'),
    'nut_3': ('Item_NutBag_Large', 'Forge_ObsidianClasp'),
    'silver_scale': ('Item_Scale_Silver', 'Forge_SilverScalePlate'),
    'golden_scale': ('Item_Scale_Gold', 'Forge_GoldScalePlate'),
    'boomerang': ('Item_Boomerang', 'Forge_CrescentWing'),
    'hookshot_1': ('Item_Hookshot', 'Forge_GrappleClaw'),
    'longshot': ('Item_Longshot', 'Forge_GrappleClaw'),
    'lens': ('Armor_GlassTruth', 'Forge_CrystalLens'),
    'hammer': ('Item_Hammer', 'Forge_MeteoriteHead'),
    'mirror_shield': ('Weapon_Shield_Mirror', 'Forge_MirrorGlass'),
    'iron_boots': ('Armor_Adult_HeavyBoot', 'Forge_IronBootsPlate'),
    'hover_boots': ('Armor_Adult_HoverBoot', 'Forge_WingedAnklet'),
    'adult_bunny_hood': ('Armor_Child_Mask_Bunny', 'Forge_BunnyEars'),
    'dins_fire': ('Item_DinFire', 'Forge_FairyCore_Fire'),
    'farores_wind': ('Item_FaroreWind', 'Forge_FairyCore_Wind'),
    'nayrus_love': ('Item_NayruLove', 'Forge_FairyCore_Water'),
    'fire_arrows': ('Item_Arrow_Fire', 'Forge_BowGem_Fire'),
    'ice_arrows': ('Item_Arrow_Ice', 'Forge_BowGem_Ice'),
    'light_arrows': ('Item_Arrow_Light', 'Forge_BowGem_Light'),
}

COMPONENT_ICONS = {
    # Bag & Quiver capacity upgrades
    'Item_Part_BombBag2A': 'Forge_HidePouch',
    'Item_Part_BombBag2B': 'Forge_BlastPowder',
    'Item_Part_BombBag2C': 'Forge_BrassBuckle',
    'Item_Part_BombBag3A': 'Forge_HidePouch',
    'Item_Part_BombBag3B': 'Forge_BlastPowder',
    'Item_Part_BombBag3C': 'Forge_RubyClasp',
    'Item_Part_Quiver2A': 'Forge_QuiverTube',
    'Item_Part_Quiver2B': 'Forge_LeatherStrap',
    'Item_Part_Quiver2C': 'Forge_BrassBuckle',
    'Item_Part_Quiver3A': 'Forge_ForestLeather',
    'Item_Part_Quiver3B': 'Forge_QuiverTube',
    'Item_Part_Quiver3C': 'Forge_SageFeather',
    'Item_Part_Bullet2A': 'Forge_WovenSack',
    'Item_Part_Bullet2B': 'Forge_SinewCord',
    'Item_Part_Bullet2C': 'Forge_LeatherStrap',
    'Item_Part_Bullet3A': 'Forge_GoldScalePlate',
    'Item_Part_Bullet3B': 'Forge_ElvenSilk',
    'Item_Part_Bullet3C': 'Forge_BalanceGem',
    'Item_Part_Stick2A': 'Forge_SlingshotYoke',
    'Item_Part_Stick2B': 'Forge_LeatherStrap',
    'Item_Part_Stick2C': 'Forge_BrassBuckle',
    'Item_Part_Stick3A': 'Forge_IronwoodHaft',
    'Item_Part_Stick3B': 'Forge_SinewCord',
    'Item_Part_Stick3C': 'Forge_HidePouch',
    'Item_Part_Nut2A': 'Forge_WovenSack',
    'Item_Part_Nut2B': 'Forge_BrassBuckle',
    'Item_Part_Nut2C': 'Forge_SinewCord',
    'Item_Part_Nut3A': 'Forge_WovenSack',
    'Item_Part_Nut3B': 'Forge_ObsidianClasp',
    'Item_Part_Nut3C': 'Forge_ElvenSilk',
    # Zora Scales
    'Item_Part_SilverScA': 'Forge_SilverScalePlate',
    'Item_Part_SilverScB': 'Forge_FinBacking',
    'Item_Part_SilverScC': 'Forge_ZoraPearl',
    'Item_Part_GoldScA': 'Forge_GoldScalePlate',
    'Item_Part_GoldScB': 'Forge_ZoraPearl',
    'Item_Part_GoldScC': 'Forge_FairyCore_Water',
    # Core progression gear
    'Item_Part_Sling1A': 'Forge_SlingshotYoke',
    'Item_Part_Sling1B': 'Forge_SinewCord',
    'Item_Part_Sling1C': 'Forge_WovenSack',
    'Item_Part_BoomA': 'Forge_CrescentWing',
    'Item_Part_BoomB': 'Forge_BalanceGem',
    'Item_Part_BoomC': 'Forge_BrassBuckle',
    'Item_Part_BombBag1A': 'Forge_HidePouch',
    'Item_Part_BombBag1B': 'Forge_BlastPowder',
    'Item_Part_BombBag1C': 'Forge_SinewCord',
    'Item_Part_Bow1A': 'Forge_BowStave',
    'Item_Part_Bow1B': 'Forge_SinewCord',
    'Item_Part_Bow1C': 'Forge_BowSight',
    'Item_Part_Hook1A': 'Forge_GrappleClaw',
    'Item_Part_Hook1B': 'Forge_ChainCoil',
    'Item_Part_Hook1C': 'Forge_RecoilSpring',
    'Item_Part_LensA': 'Forge_CrystalLens',
    'Item_Part_LensB': 'Forge_SpellSeal_Ruby',
    'Item_Part_LensC': 'Forge_IronwoodHaft',
    'Item_Part_Hook2A': 'Forge_GrappleClaw',
    'Item_Part_Hook2B': 'Forge_ChainCoil',
    'Item_Part_Hook2C': 'Forge_RecoilSpring',
    'Item_Part_HammerA': 'Forge_MeteoriteHead',
    'Item_Part_HammerB': 'Forge_IronwoodHaft',
    'Item_Part_HammerC': 'Forge_DamascusWedge',
    'Item_Part_MirrorA': 'Forge_MirrorGlass',
    'Item_Part_MirrorB': 'Forge_RubyClasp',
    'Item_Part_MirrorC': 'Forge_LeatherStrap',
    'Item_Part_IronBtA': 'Forge_IronBootsPlate',
    'Item_Part_IronBtB': 'Forge_LeadSole',
    'Item_Part_IronBtC': 'Forge_BrassBuckle',
    'Item_Part_HoverBtA': 'Forge_HoverInsole',
    'Item_Part_HoverBtB': 'Forge_WingedAnklet',
    'Item_Part_HoverBtC': 'Forge_HoverHeel',
    'Item_Part_BunnyA': 'Forge_BunnyEars',
    'Item_Part_BunnyB': 'Forge_ObsidianClasp',
    'Item_Part_BunnyC': 'Forge_ElvenSilk',
    # Fairy spells
    'Item_Part_DinFireA': 'Forge_FairyCore_Fire',
    'Item_Part_DinFireB': 'Forge_SpellSeal_Ruby',
    'Item_Part_DinFireC': 'Forge_FireOilVial',
    'Item_Part_FaroreA': 'Forge_FairyCore_Wind',
    'Item_Part_FaroreB': 'Forge_SpellSeal_Emerald',
    'Item_Part_FaroreC': 'Forge_SageFeather',
    'Item_Part_NayruA': 'Forge_FairyCore_Water',
    'Item_Part_NayruB': 'Forge_SpellSeal_Sapphire',
    'Item_Part_NayruC': 'Forge_CrystalLens',
    # Bow elemental socket gemstones
    'Item_Part_BowGemF': 'Forge_BowGem_Fire',
    'Item_Part_BowGemI': 'Forge_BowGem_Ice',
    'Item_Part_BowGemL': 'Forge_BowGem_Light',
}


def forging_recipe_icons(recipe_id: str) -> tuple[str, ...]:
    """Return ordered icon token candidates ``(romfs_icon, bundled_fallback, ...)`` for ``recipe_id``."""
    return RECIPE_ICONS.get(str(recipe_id), ('Forge_Medigoron',))


def forging_component_icon(actor_or_name: str) -> str:
    """Return bundled custom icon token ``Forge_*`` for a component actor or display name."""
    key = str(actor_or_name or '').strip()
    if key in COMPONENT_ICONS:
        return COMPONENT_ICONS[key]
    comp = forging.component_by_name(key)
    if comp is not None and comp.actor in COMPONENT_ICONS:
        return COMPONENT_ICONS[comp.actor]
    return 'Forge_DamascusWedge'


def all_icon_names():
    from oot_rando.tracker.dpad_state import DPAD_ICON_NAMES
    return sorted((
        {name for names in ICONS.values() for name in names}
        | {SMALL_KEY_ICON, BOSS_KEY_ICON, MAP_ICON, COMPASS_ICON, 'Obj_Rupee_Green', 'Item_Token_Gold'}
        | set(FORGING_ROMFS_ICONS)
        | set(DPAD_ICON_NAMES)
    ) - BUNDLED_ICONS)


def _raw_overlay_model(inventory, readable, tracked, checks, states, keys=(), *, dpad=None):
    from oot_rando.tracker.dpad_state import default_dpad_state
    """Everything the HUD draws, from the tracker's observations only.

    inventory: {item: level} observed in the save; readable: items whose flag the save holds;
    tracked: items the seed has inventory rules for. An item outside both is 'unknown' (never
    shown as missing: the save simply does not tell). keys: the tracker's dungeon keys,
    ``[(dungeon, (found, total) or None, boss key or None)]`` (one cell each).
    """
    cells = []
    for row in GRID:
        line = []
        for item, abbr, label, levels, colour in row:
            level = int(inventory.get(item, 0))
            eff_label = label
            eff_icon = icon_name(item, level)
            if item == 'Zeldas Letter' and int(inventory.get('Zeldas Letter', 0)) == 0 and int(inventory.get('Rutos Letter', 0)) > 0:
                level = 1
                eff_label = "Ruto's Letter"
                eff_icon = icon_name('Rutos Letter', 1)
            if level:
                state = 'owned'
            elif item in tracked and item in readable:
                state = 'missing'
            else:
                state = 'unknown'
            line.append({'item': item, 'abbr': abbr, 'label': eff_label, 'level': level,
                         'levels': levels, 'colour': colour, 'state': state,
                         'icon': eff_icon,
                         'shape': SHAPES.get(item, 'medallion' if item.endswith('Medallion') else None)})
        cells.append(line)
    souls = sorted(item for item in tracked if item.startswith('Soul ('))
    soul_count = (sum(1 for item in souls if inventory.get(item)), len(souls)) if souls else None
    active_checks = [c for c in (checks or ()) if not (isinstance(c, dict) and c.get('randomized') is False)]
    done = sum(1 for check in active_checks if states.get(check['id'], {}).get('completed'))
    def _song_owned(name):
        if inventory.get(name, 0):
            return True
        alt = name.replace('s ', chr(39) + 's ')
        if inventory.get(alt, 0):
            return True
        if name in ('Scarecrows Song', 'Scarecrow Song'):
            return bool(inventory.get('Scarecrow Song', 0) or inventory.get('Scarecrows Song', 0) or inventory.get("Scarecrow's Song", 0))
        return False

    songs = [
        [{'item': item, 'abbr': abbr, 'icon': icon, 'colour': colour, 'owned': _song_owned(item)}
         for item, abbr, icon, colour in srow]
        for srow in SONG_ROWS
    ]
    key_cells = [{'dungeon': dungeon, 'abbr': KEY_ABBR.get(dungeon, dungeon[:2]), 'small': small, 'boss': boss,
                  'complete': (small is None or small[0] >= small[1]) and boss is not False}
                 for dungeon, small, boss in keys or ()]
    hearts_val = max(3, int(inventory.get('Hearts') or (3 + int(inventory.get('Heart Container', 0)) + int(inventory.get('Piece of Heart', 0)) // 4)))
    return {'cells': cells, 'songs': songs, 'keys': key_cells, 'souls': soul_count, 'hearts': hearts_val, 'done': done, 'total': len(active_checks),
            'dpad': dict(dpad) if isinstance(dpad, dict) else default_dpad_state('child')}


# ---------------------------------------------------------------- Windows window
KEY = '#010203'          # transparent colour key: no background panel at all
SHADOW = '#000000'       # text outline, readable over the game without a panel
TEXT, ACCENT = '#e8edf2', '#a2e2b8'
MISSING_FG, UNKNOWN_FG = '#7a848e', '#5a636c'
GWL_EXSTYLE = -20
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x8, 0x20, 0x80
WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x80000, 0x8000000
# Not WS_EX_TRANSPARENT: the drawn pixels take the mouse (drag); colour-keyed pixels
# stay click-through, and NOACTIVATE keeps the game in front (pad and sound kept).
HUD_STYLE = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
POSITION_FILE = state_dir() / 'overlay_position.json'
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
HWND_TOPMOST = -1
from oot_rando.pc_port import is_port_process


class _Win32:
    def __init__(self):
        from ctypes import wintypes
        self.wt = wintypes
        self.user32, self.kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        u, k = self.user32, self.kernel32
        self.enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        get_long = getattr(u, 'GetWindowLongPtrW', None) or u.GetWindowLongW
        set_long = getattr(u, 'SetWindowLongPtrW', None) or u.SetWindowLongW
        get_long.restype = ctypes.c_ssize_t
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        set_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        self._get_window_long = get_long
        self._set_window_long = set_long

        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindow.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.IsIconic.argtypes = [wintypes.HWND]
        u.IsIconic.restype = wintypes.BOOL
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetClientRect.restype = wintypes.BOOL
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.ClientToScreen.restype = wintypes.BOOL
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = wintypes.c_int if hasattr(wintypes, 'c_int') else ctypes.c_int
        u.EnumWindows.argtypes = [self.enum_proc, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HMONITOR
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        u.MonitorFromPoint.restype = wintypes.HMONITOR
        u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
        u.GetMonitorInfoW.restype = wintypes.BOOL

        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL

    def _hwnd(self, hwnd):
        return hwnd if isinstance(hwnd, ctypes.c_void_p) else self.wt.HWND(hwnd)

    def pid(self, hwnd):
        pid = self.wt.DWORD()
        self.user32.GetWindowThreadProcessId(self._hwnd(hwnd), ctypes.byref(pid))
        return pid.value

    def exe(self, pid):
        handle = self.kernel32.OpenProcess(0x1000, False, self.wt.DWORD(int(pid)))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ''
        h = handle if isinstance(handle, ctypes.c_void_p) else self.wt.HANDLE(handle)
        try:
            size = self.wt.DWORD(520)
            buffer = ctypes.create_unicode_buffer(size.value)
            if self.kernel32.QueryFullProcessImageNameW(h, 0, buffer, ctypes.byref(size)):
                return buffer.value
            return ''
        finally:
            self.kernel32.CloseHandle(h)

    def client_rect(self, hwnd):
        rect, origin = self.wt.RECT(), self.wt.POINT(0, 0)
        h = self._hwnd(hwnd)
        if not self.user32.GetClientRect(h, ctypes.byref(rect)) or not self.user32.ClientToScreen(h, ctypes.byref(origin)):
            return None
        return origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top

    def _title(self, hwnd):
        try:
            buf = ctypes.create_unicode_buffer(256)
            length = self.user32.GetWindowTextW(self._hwnd(hwnd), buf, 256)
            return buf.value[:length] if length > 0 else ''
        except Exception:
            return ''

    def find_game(self):
        """The largest visible top-level window of a PC port process (both legacy single-exe
        ``bin/longshot.exe`` and split ``Longshot.exe`` supervisor + ``builds/<id>/longshot-game.exe``)."""
        found, proc_info = [], {}

        def visit(hwnd, _):
            if self.user32.IsWindowVisible(hwnd):
                pid = self.pid(hwnd)
                if pid not in proc_info:
                    image = self.exe(pid)
                    exe_name = Path(image).name.lower() if image else ''
                    tier = 2 if exe_name == 'longshot-game.exe' else (1 if is_port_process(image) else 0)
                    proc_info[pid] = tier
                tier = proc_info[pid]
                if tier:
                    title_low = self._title(hwnd).lower()
                    if any(
                        skip in title_low
                        for skip in ('loading pipelines', 'preparing shaders', 'longshot builder', 'fullscreen tracker')
                    ):
                        return True
                    rect = self.client_rect(hwnd)
                    if rect and rect[2] > 0 and rect[3] > 0:
                        found.append((tier, rect[2] * rect[3], hwnd, pid))
            return True
        self.user32.EnumWindows(self.enum_proc(visit), 0)
        return max(found)[2:] if found else (None, None)


def decoder_pythons():
    """Interpreters able to run icon_extract.py: HookshotBuilder's bundled Python first."""
    import sys
    found = []
    base = Path(os.environ.get('LOCALAPPDATA', '')) / 'HookshotBuilder' / 'versions'
    if base.is_dir():
        found += sorted(base.glob('*/HookshotBuilder/tools/python/python.exe'), reverse=True)
    if not getattr(sys, 'frozen', False):   # a portable build's executable is the application itself
        found.append(Path(sys.executable))
    return found


class IconCache:
    """Game icons as Tk images, extracted once from the player's RomFS into `folder`."""
    def __init__(self, folder, romfs=None, nup=None):
        self.folder, self.romfs = Path(folder), Path(romfs) if romfs else None
        self.nup = Path(nup) if nup else None   # the game package: icons without an extracted RomFS
        self.images, self.version, self.status = {}, 0, ''
        self._thread = None

    def missing(self):
        return [n for n in all_icon_names() if not (self.folder / f'{n}.png').is_file()]

    def ensure(self, done=None):
        """Extract missing icons in the background; `done()` is called from that thread."""
        import subprocess
        import threading
        names = self.missing()
        if not names or (self._thread and self._thread.is_alive()):
            return
        has_romfs = bool(self.romfs and (self.romfs / 'UI' / 'Tex' / 'Icon').is_dir())
        has_nup = bool(self.nup and self.nup.is_file())
        if not has_romfs and not has_nup:
            self.status = 'icons: RomFS not found'
            return
        script = resource('tracker', 'icon_extract.py')

        def in_process():
            """Decode here when this interpreter has the decoder (the portable builds bundle it)."""
            try:
                import texture2ddecoder  # noqa: F401
                from PIL import Image
            except ImportError:
                return False
            from oot_rando.tracker.icon_extract import decode_icon_bytes
            self.folder.mkdir(parents=True, exist_ok=True)
            nup = None
            count = 0
            try:
                for name in names:
                    member = f'UI/Tex/Icon/{name}.bntx.zs'
                    try:
                        if has_romfs and (self.romfs / member).is_file():
                            raw = (self.romfs / member).read_bytes()
                        elif has_nup:
                            if nup is None:
                                from oot_rando.formats.inspect_nup import Nup
                                nup = Nup(self.nup)
                            raw = nup.read(nup.latest('romfs/' + member))
                        else:
                            continue
                        image = decode_icon_bytes(raw)
                        image.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
                        image.save(self.folder / f'{name}.png')
                        count += 1
                    except Exception:   # one bad icon must not stop the others
                        continue
            finally:
                if nup is not None:
                    nup.stream.close()
            self.status = f'icons: {count} extracted' if count else 'icons: extraction failed'
            return bool(count)

        def work():
            if in_process() or not has_romfs:
                self.version += 1
                if done:
                    done()
                return
            for python in decoder_pythons():
                if not python.is_file():
                    continue
                try:
                    result = subprocess.run([str(python), '-I', str(script), str(self.romfs), str(self.folder),
                                             str(ICON_SIZE)] + names, capture_output=True, text=True, timeout=300,
                                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                except (OSError, subprocess.SubprocessError):
                    continue
                if 'ok ' in result.stdout:
                    self.status = f"icons: {result.stdout.count('ok ')} extracted"
                    break
                self.status = 'icons: ASTC decoder unavailable'
            self.version += 1
            if done:
                done()
        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def get(self, name, size, owned):
        """A PhotoImage, or None (no file yet, or Pillow without Tk support)."""
        key = (name, size, owned)
        if key in self.images:
            return self.images[key]
        path = self.folder / f'{name}.png'
        if not path.is_file():
            for cand in (
                resource('gui', 'icons') / f'{name}.png',
                Path(__file__).resolve().parent.parent / 'gui' / 'icons' / f'{name}.png',
            ):
                if cand.is_file():
                    path = cand
                    break
        image = None
        if path.is_file():
            try:
                from PIL import Image, ImageTk
                with Image.open(path) as raw_img:
                    picture = raw_img.convert('RGBA')
                picture.thumbnail((size, size), Image.LANCZOS)
                if not owned:
                    grey = picture.convert('LA').convert('RGBA')
                    alpha = grey.getchannel('A').point(lambda a: a * 50 // 100)
                    grey.putalpha(alpha)
                    picture = grey
                image = ImageTk.PhotoImage(picture)
            except (ImportError, OSError, ValueError):
                image = None
        if image is not None:   # (a missing file may appear once extraction ends)
            if len(self.images) >= 256:
                stale = [k for k in self.images if k[1] != size]
                for k in stale:
                    self.images.pop(k, None)
                if len(self.images) >= 256:
                    self.images.clear()
            self.images[key] = image
        return image


class GameHud:
    """Toggle with toggle(); feed with update(model). Follows the game window by itself."""
    TICK_MS = 250

    def __init__(self, root, preview=None, icons=None, position_file=POSITION_FILE):
        self.root = root
        self.position_file = Path(position_file) if position_file else None
        self.offset = self._load_offset()   # (x, y) from the game's client corner, None = default
        self.drag, self.client = None, None
        self.icons = icons
        self.preview = os.environ.get('OOT_HUD_PREVIEW') == '1' if preview is None else preview
        self.enabled, self.model, self.drawn = False, None, None
        self._model_rev, self._last_geom = 0, None
        self.game, self.game_pid, self.rescan = None, None, 0
        self.shown, self.status = False, 'Overlay hidden'
        self.win = _Win32()
        self.top = tk.Toplevel(root)
        self.top.overrideredirect(True)
        self.top.configure(background=KEY)
        self.top.attributes('-topmost', True)
        self.top.attributes('-transparentcolor', KEY)
        self.top.attributes('-alpha', 0.9)
        self.canvas = tk.Canvas(self.top, background=KEY, highlightthickness=0, borderwidth=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<ButtonPress-1>', self._drag_start)
        self.canvas.bind('<B1-Motion>', self._drag_move)
        self.canvas.bind('<ButtonRelease-1>', self._drag_end)
        self.top.geometry('1x1+-32000+-32000')
        self.top.update_idletasks()
        self.hwnd = int(self.top.wm_frame(), 16)
        self._apply_style()
        self.win.user32.ShowWindow(self.win.wt.HWND(self.hwnd), SW_HIDE)
        self.root.after(self.TICK_MS, self._tick)

    def _apply_style(self):
        h = self.win.wt.HWND(self.hwnd)
        style = self.win._get_window_long(h, GWL_EXSTYLE)
        wanted = (style | HUD_STYLE) & ~WS_EX_TRANSPARENT
        if style != wanted:
            self.win._set_window_long(h, GWL_EXSTYLE, wanted)

    # ------------------------------------------------------------ position
    def _load_offset(self):
        try:
            value = json.loads(self.position_file.read_text(encoding='utf-8'))
            return int(value['x']), int(value['y'])
        except Exception:
            return None

    def _save_offset(self):
        if not self.position_file or self.offset is None:
            return
        try:
            self.position_file.parent.mkdir(parents=True, exist_ok=True)
            self.position_file.write_text(json.dumps({'x': self.offset[0], 'y': self.offset[1]}), encoding='utf-8')
        except OSError:
            pass

    def _drag_start(self, event):
        self.drag = (event.x_root, event.y_root, self.top.winfo_x(), self.top.winfo_y())

    def _drag_move(self, event):
        if not self.drag:
            return
        sx, sy, wx, wy = self.drag
        self.top.geometry(f'+{wx + event.x_root - sx}+{wy + event.y_root - sy}')

    def _drag_end(self, event):
        if not self.drag:
            return
        self._drag_move(event)
        self.top.update_idletasks()
        self.drag = None
        if self.client:
            self.offset = (self.top.winfo_x() - self.client[0], self.top.winfo_y() - self.client[1])
            self._save_offset()

    def place(self, client, size, margin):
        """Top-left corner of the HUD: saved offset, kept inside the game's client area."""
        x, y, width, height = client
        w, h = size
        dx, dy = self.offset if self.offset is not None else (margin, margin)
        dx = max(0, min(dx, width - w)) if width > w else 0
        dy = max(0, min(dy, height - h)) if height > h else 0
        return x + dx, y + dy

    def toggle(self):
        self.enabled = not self.enabled
        self._tick(reschedule=False)
        return self.enabled

    def update(self, model):
        self.model = model   # drawn at the next tick (≤ 250 ms)
        self._model_rev += 1

    def _target(self):
        """(x, y, width, height) of the game's client area when the HUD should show, else None."""
        if self.preview:
            return 0, 0, 1280, 720
        u = self.win.user32
        if self.game and not u.IsWindow(self.win.wt.HWND(self.game)):
            self.game = None
        if not self.game:
            self.rescan -= 1
            if self.rescan > 0:
                self.status = 'Overlay: game not found (Hookshot / Longshot)'
                return None
            self.rescan = 8   # ~2 s between window scans
            self.game, self.game_pid = self.win.find_game()
            if not self.game:
                self.status = 'Overlay: game not found (Hookshot / Longshot)'
                return None
        if u.IsIconic(self.win.wt.HWND(self.game)):
            self.status = 'Overlay: game minimised'
            return None
        foreground = u.GetForegroundWindow()
        if not foreground or self.win.pid(foreground) != self.game_pid:
            self.status = 'Overlay: waiting for the game in the foreground'
            return None
        self.status = 'Overlay on'
        return self.win.client_rect(self.game)

    def _tick(self, reschedule=True):
        try:
            target = self._target() if self.enabled else None
            if not self.enabled:
                self.status = 'Overlay hidden'
            if target and self.model:
                self.client = target
                scale = max(0.8, min(1.5, target[3] / 720))
                w, h = self._draw(scale)
                if not self.drag:   # never fight the mouse while dragging
                    left, top = self.place(target, (w, h), int(8 * scale))
                    geom = (w, h, left, top)
                    if geom != self._last_geom:
                        self.top.geometry(f'{w}x{h}+{left}+{top}')
                        self._last_geom = geom
                self._apply_style()
                u = self.win.user32
                if not self.shown:
                    u.ShowWindow(self.win.wt.HWND(self.hwnd), SW_SHOWNOACTIVATE)
                    self.shown = True
                u.SetWindowPos(self.win.wt.HWND(self.hwnd), self.win.wt.HWND(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            elif self.shown:
                self.win.user32.ShowWindow(self.win.wt.HWND(self.hwnd), SW_HIDE)
                self.shown = False
        except tk.TclError:
            return
        if reschedule:
            self.root.after(self.TICK_MS, self._tick)

    def _draw(self, scale):
        key = (self._model_rev, scale, self.icons.version if self.icons else 0)
        if key == self.drawn:
            return self._size
        self.drawn = key
        m, c = self.model, self.canvas
        c.delete('all')
        s = lambda v: max(1, int(round(v * scale)))
        cell, gap, pad, line = s(22), s(2), s(2), s(13)
        cols = max([len(row) for row in m['cells']] + [len(m.get('keys') or ())])
        width = 2 * pad + cols * cell + (cols - 1) * gap
        text_lines = 1 + bool(m['souls']) + bool((m.get('forging') or {}).get('enabled'))   # soul, forge, and check counts
        rows = len(m['cells']) + bool(m.get('keys'))
        dpad_tile = s(18)
        dpad_gap = s(2)
        dpad_h = 3 * dpad_tile + 2 * dpad_gap + line + s(6)
        height = 2 * pad + rows * (cell + gap) + s(4) + text_lines * line + dpad_h
        abbr_font = ('Segoe UI', -s(9), 'bold')
        level_font = ('Segoe UI', -s(8), 'bold')
        bold = ('Segoe UI', -s(10), 'bold')

        def label(x, y, value, fill, font, anchor):
            # Dark outline instead of a background panel.
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
                c.create_text(x + ox, y + oy, text=value, fill=SHADOW, font=font, anchor=anchor)
            c.create_text(x, y, text=value, fill=fill, font=font, anchor=anchor)
        y = pad
        for row in m['cells']:
            x = pad
            for entry in row:
                state = entry['state']
                picture = (self.icons.get(entry['icon'], cell, state == 'owned')
                           if self.icons and entry['icon'] and state != 'unknown' else None)
                if picture:
                    c.create_image(x + cell / 2, y + cell / 2, image=picture)
                elif entry['shape'] and state != 'unknown':
                    colour = entry['colour'] if state == 'owned' else ''   # missing: outline only
                    edge = TEXT if state == 'owned' else MISSING_FG
                    inset = s(5)
                    if entry['shape'] == 'stone':
                        c.create_polygon(x + cell / 2, y + inset, x + cell - inset, y + cell / 2, x + cell / 2,
                                         y + cell - inset, x + inset, y + cell / 2, fill=colour, outline=edge,
                                         width=max(1, s(1.5)))
                    else:
                        c.create_oval(x + inset, y + inset, x + cell - inset, y + cell - inset, fill=colour,
                                      outline=edge, width=max(1, s(2)))
                else:
                    fg, text = {'owned': (TEXT, entry['abbr']), 'missing': (MISSING_FG, entry['abbr']),
                                'unknown': (UNKNOWN_FG, '?')}[state]
                    if state == 'owned':
                        c.create_rectangle(x, y, x + cell, y + cell, fill=entry['colour'], outline='')
                    label(x + cell / 2, y + cell / 2, text, fg, abbr_font, 'center')
                    # Fallback only: with game icons, each level already has its own picture.
                    if entry['levels'] > 1 and entry['level'] >= 1:
                        label(x + cell - s(1), y + cell, str(entry['level']), ACCENT, level_font, 'se')
                x += cell + gap
            y += cell + gap
        if m.get('keys'):
            # One cell per dungeon: abbreviation top left, boss key top right (game icon,
            # greyed while missing), small keys found/total below.
            small_font = ('Segoe UI', -s(7), 'bold')
            x = pad
            for entry in m['keys']:
                small, boss = entry['small'], entry['boss']
                if boss is not None:
                    mark = self.icons.get(BOSS_KEY_ICON, s(12), boss) if self.icons else None
                    if mark:
                        c.create_image(x + cell - s(5), y + s(6), image=mark)
                    else:
                        c.create_oval(x + cell - s(8), y + s(1), x + cell - s(1), y + s(8),
                                      fill='#d9b13b' if boss else '', outline='#d9b13b' if boss else MISSING_FG)
                label(x + s(1), y, entry['abbr'], TEXT if entry['complete'] else MISSING_FG, small_font, 'nw')
                if small:
                    fill = ACCENT if small[0] >= small[1] else TEXT if small[0] else MISSING_FG
                    label(x + cell / 2, y + cell, f'{small[0]}/{small[1]}', fill, level_font, 's')
                x += cell + gap
            y += cell + gap
        y += s(4)

        def count(name, done, total):
            nonlocal y
            label(pad, y, name, TEXT, bold, 'nw')
            label(width - pad, y, f'{done}/{total}', ACCENT, bold, 'ne')
            y += line
        if m['souls']:
            count('Souls', *m['souls'])
        fg_info = m.get('forging') or {}
        if fg_info.get('enabled'):
            count('Forge', fg_info.get('crafted_count', 0), fg_info.get('total_recipes', 0) or len(forging.RECIPES))
        count('Checks', m['done'], m['total'])
        dpad = m.get('dpad') or {}
        dpad_y = y + s(4)
        dpad_w = 3 * dpad_tile + 2 * dpad_gap
        dpad_x = max(pad, (width - dpad_w) // 2)
        tiny_font = ('Segoe UI', -max(6, s(6.5)), 'bold')
        cx0 = dpad_x + dpad_tile + dpad_gap
        cy0 = dpad_y + dpad_tile + dpad_gap
        c.create_rectangle(cx0, cy0, cx0 + dpad_tile, cy0 + dpad_tile, fill='#1b222c', outline='#38465a')
        label(cx0 + dpad_tile / 2, cy0 + dpad_tile / 2, '2x', MISSING_FG, tiny_font, 'center')
        slots = (
            ('up', cx0, dpad_y, '↑', 'Mk'),
            ('down', cx0, dpad_y + 2 * (dpad_tile + dpad_gap), '↓', 'Bt'),
            ('left', dpad_x, cy0, '←', 'Oc'),
            ('right', dpad_x + 2 * (dpad_tile + dpad_gap), cy0, '→', 'Tr'),
        )
        for side, sx, sy, arrow, fallback in slots:
            info = dpad.get(side) if isinstance(dpad.get(side), dict) else {}
            owned = int(info.get('owned') or 0)
            active = bool(info.get('active'))
            actor = str(info.get('actor') or '')
            border = ACCENT if active else ('#64748b' if owned > 0 else '#2b3748')
            fill_bg = '#162830' if active else '#11161d'
            c.create_rectangle(sx, sy, sx + dpad_tile, sy + dpad_tile, fill=fill_bg, outline=border, width=max(1, s(1.2 if active else 1)))
            pic = self.icons.get(actor, dpad_tile - s(2), owned > 0) if (self.icons and actor) else None
            if pic:
                c.create_image(sx + dpad_tile / 2, sy + dpad_tile / 2, image=pic)
            else:
                fg_c = TEXT if owned > 0 else MISSING_FG
                label(sx + dpad_tile / 2, sy + dpad_tile / 2, arrow if not owned else fallback, fg_c, tiny_font, 'center')
            if info.get('dual'):
                badge_c = '#fcd34d' if owned >= 2 or (side == 'right' and owned >= 1) else MISSING_FG
                label(sx + dpad_tile - s(1), sy + s(1), '2x', badge_c, tiny_font, 'ne')
            if side == 'right' and owned > 0:
                idx_v = int(info.get('index') or 0)
                cnt_txt = f'{idx_v}/{owned}' if idx_v > 0 else f'{owned}'
                label(sx + dpad_tile - s(1), sy + dpad_tile, cnt_txt, ACCENT if active else TEXT, tiny_font, 'se')
        right_info = dpad.get('right') if isinstance(dpad.get('right'), dict) else {}
        r_lbl = str(right_info.get('label') or 'Trade')
        r_owned = int(right_info.get('owned') or 0)
        r_idx = int(right_info.get('index') or 0)
        if right_info.get('active') and r_owned > 0:
            cap = f'→ {r_lbl} ({r_idx}/{r_owned})' if r_owned > 1 else f'→ {r_lbl}'
            cap_c = ACCENT
        elif r_owned > 0:
            cap = f'→ 2x: {r_lbl} ({r_owned})'
            cap_c = TEXT
        else:
            cap = '↑↓→ 2x swap'
            cap_c = MISSING_FG
        label(width / 2, dpad_y + 3 * dpad_tile + 2 * dpad_gap + s(2), cap, cap_c, tiny_font, 'n')
        self._size = (width, height)
        return self._size


def demo_model():
    """A plausible model for previews (OOT_HUD_PREVIEW=1 python game_overlay.py)."""
    owned = {'Kokiri Sword': 1, 'Deku Shield': 1, 'Slingshot': 1, 'Bomb Bag': 2, 'Progressive Hookshot': 1,
             'Ocarina': 1, 'Kokiri Emerald': 1, 'Forest Medallion': 1, 'Dins Fire': 1, 'Soul (Gohma)': 1}
    tracked = {entry[0] for row in GRID for entry in row} - {'Stone of Agony'}
    tracked |= {'Soul (Gohma)', 'Soul (Dodongo)', 'Soul (Keese)'}
    checks = [{'id': str(i), 'region': region} for i, region in enumerate(
        ['Kokiri Forest'] * 6 + ['Hyrule Field'] * 4 + ['Market'] * 3 + ['Kakariko Village'] * 2 + ['Lake Hylia'])]
    states = {str(i): {'completed': i < 3, 'access': 'available' if i % 2 else 'blocked'} for i in range(len(checks))}
    keys = [('Forest Temple', (3, 5), True), ('Fire Temple', (8, 8), True), ('Water Temple', (0, 6), False),
            ('Shadow Temple', (0, 5), False), ('Spirit Temple', (1, 5), False), ('Bottom of the Well', (1, 3), None),
            ('Gerudo Training Ground', (0, 9), None), ("Ganon's Castle", (0, 2), False)]
    return overlay_model(owned, tracked, tracked, checks, states, keys)


if __name__ == '__main__':
    app = tk.Tk()
    app.title('Overlay — demo')
    hookshot = os.environ.get('OOT_HOOKSHOT_DIR')   # Hookshot folder, for the game icons
    cache = IconCache(state_dir() / 'icons', Path(hookshot) / 'romfs' if hookshot else None)
    cache.ensure()
    hud = GameHud(app, icons=cache)
    hud.update(demo_model())
    hud.toggle()
    tk.Label(app, textvariable=tk.StringVar(value='Overlay demo: close this window to quit.')).pack(padx=20, pady=20)
    app.mainloop()

_OVERLAY_AREA_EQUIV = {
    "evil desert colossus": "desert colossus",
    "great deku tree": "deku tree",
    "dodongo cavern": "dodongo's cavern",
    "inside ganondorf's castle": "ganon's castle",
    "gerudo proving grounds": "gerudo training ground",
    "mirage desert": "haunted wasteland",
    "hyrule castle town": "market",
    "ganondorf's castle": "outside ganon's castle",
    "sacred grove": "sacred forest meadow",
}


def _canonical_overlay_area(raw) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    try:
        from oot_rando.tracker.map_model import shown_region
        mapped = shown_region(s)
        if mapped:
            s = str(mapped).strip()
    except Exception:
        pass
    low = s.casefold()
    return _OVERLAY_AREA_EQUIV.get(low, low)


def _is_overlay_llr_check(chk) -> bool:
    reg = _canonical_overlay_area(chk.get("region") or chk.get("area"))
    if reg == "lon lon ranch":
        return True
    if reg != "hyrule field":
        return False
    name = str(chk.get("name") or chk.get("label") or "").strip().casefold()
    cid = str(chk.get("id") or "").strip().casefold()
    return name.startswith(("llr ", "llr_", "lon lon ")) or "lonlon" in cid


def _is_overlay_lh_check(chk) -> bool:
    reg = _canonical_overlay_area(chk.get("region") or chk.get("area"))
    if reg == "lake hylia":
        return True
    if reg != "hyrule field":
        return False
    name = str(chk.get("name") or chk.get("label") or "").strip().casefold()
    return name.startswith(("lh ", "lh_", "lake hylia"))


def _check_matches_overlay_area(chk, low_area: str) -> bool:
    canon_target = _canonical_overlay_area(low_area)
    if not canon_target:
        return False
    if canon_target == "lon lon ranch":
        return _is_overlay_llr_check(chk)
    if canon_target == "lake hylia":
        return _is_overlay_lh_check(chk)
    reg = _canonical_overlay_area(chk.get("region") or chk.get("area"))
    if canon_target == "hyrule field":
        return reg == "hyrule field" and not _is_overlay_llr_check(chk) and not _is_overlay_lh_check(chk)
    return reg == canon_target


def check_matches_overlay_area(chk, area_name: str | None) -> bool:
    """Return True iff ``chk`` belongs to ``area_name`` under the Current Area Checks HUD rules."""
    return _check_matches_overlay_area(chk, _canonical_overlay_area(area_name))


def required_other_age(chk, st, current_age: str | None, meta_row=None) -> str | None:
    """Return 'adult' or 'child' when an uncompleted available/partial check requires swapping age, else None."""
    age = str(current_age or "").strip().casefold()
    if age not in ("child", "adult"):
        return None
    st_dict = st or {}
    if st_dict.get("completed") or st_dict.get("access") not in ("available", "partial"):
        return None
    other = "adult" if age == "child" else "child"
    lbl = str((chk or {}).get("label") or (chk or {}).get("name") or "").strip().casefold()
    if lbl.endswith("(child)") and age != "child":
        return "child"
    if lbl.endswith("(adult)") and age != "adult":
        return "adult"
    avail_ages = st_dict.get("available_ages")
    if avail_ages:
        if age in avail_ages:
            return None
        return other
    from oot_rando.tracker.auto_tracker import infer_banc_age_only
    banc_only = infer_banc_age_only(chk, meta_row)
    if banc_only and banc_only != age:
        return banc_only
    return None


def compute_area_check_counts(checks, states, area_name: str | None, current_age: str | None = None) -> tuple[int, int, int, int]:
    """Return ``(available_now, available_overall, done, total)`` capping grouped 'partial' checks."""
    clean_area = str(area_name or "").strip()
    age_clean = str(current_age or "").strip().casefold()
    if age_clean not in ("child", "adult"):
        age_clean = ""
    if not clean_area or not checks:
        return 0, 0, 0, 0
    low_area = clean_area.casefold()
    a_avail, a_now, a_done, a_total = 0, 0, 0, 0
    grp_caps: dict[str, int] = {}
    grp_avail: dict[str, int] = {}
    grp_now: dict[str, int] = {}
    for chk in checks:
        if isinstance(chk, dict) and chk.get("randomized") is False:
            continue
        if not _check_matches_overlay_area(chk, low_area):
            continue
        a_total += 1
        st = (states or {}).get(chk.get("id")) or {}
        if st.get("completed"):
            a_done += 1
            continue
        acc = st.get("access")
        if acc == "available":
            a_avail += 1
            if not age_clean or required_other_age(chk, st, age_clean) is None:
                a_now += 1
        elif acc == "partial":
            gkey = st.get("group_key")
            gcap = st.get("group_cap")
            is_now = not age_clean or required_other_age(chk, st, age_clean) is None
            if gkey and isinstance(gcap, int):
                grp_caps[str(gkey)] = gcap
                grp_avail[str(gkey)] = grp_avail.get(str(gkey), 0) + 1
                if is_now:
                    grp_now[str(gkey)] = grp_now.get(str(gkey), 0) + 1
            else:
                a_avail += 1
                if is_now:
                    a_now += 1
    for gkey, cap in grp_caps.items():
        a_avail += min(grp_avail.get(gkey, 0), cap)
        a_now += min(grp_now.get(gkey, 0), cap)
    return a_now, a_avail, a_done, a_total


_SMITHY_LABELS = {
    'medigoron': 'Medigoron',
    'biggoron': 'Biggoron',
}

_WALLET_LABELS = {
    0: 'Child Wallet (200)',
    1: 'Adult Wallet (500)',
    2: "Giant's Wallet (1000)",
}

_FORGING_BONUS_BADGES = {
    'golden_scale': ('Golden Scale Swim Speed',),
    'adult_bunny_hood': ('Adult Bunny Hood (+18% Land Speed)',),
}


def forging_overlay_summary(counts, tracked, options=None):
    """Build live smithy forging progress for the HUD, Tracker Window, and ImpShot overlay.

    Parameters
    ----------
    counts : dict | None
        Inventory / save / flag counts mapping item names, actor names, and
        ``RandoCraft.<recipe.id>`` keys to integer quantities.
    tracked : iterable | None
        Set or sequence of tracked item / flag names in the current seed.
    options : dict | None
        Optional randomizer seed options dict (reads ``multi_piece_forging``,
        ``forging_cost_tier``, ``forging_membership_card``, and category flags).
    """
    counts = counts or {}
    tracked_set = set(tracked or ())
    opts = options if isinstance(options, dict) else {}

    cost_tier = str(opts.get('forging_cost_tier') or 'normal').strip().lower()
    if cost_tier not in forging.COST_TIERS:
        cost_tier = 'normal'
    membership_required = bool(opts.get('forging_membership_card', True))

    held_components = []
    tracked_components = 0
    for comp in forging.COMPONENTS:
        if comp.name in tracked_set or comp.actor in tracked_set:
            tracked_components += 1
        qty = int(counts.get(comp.name, 0) or counts.get(comp.actor, 0) or 0)
        if qty > 0:
            held_components.append((comp.name, qty))

    tracked_recipes = [r for r in forging.RECIPES if f'RandoCraft.{r.id}' in tracked_set]
    if opts.get('multi_piece_forging'):
        target_recipes = list(forging.active_recipes(opts))
    elif tracked_recipes:
        target_recipes = tracked_recipes
    else:
        target_recipes = list(forging.RECIPES)

    membership_card = bool(counts.get('Claim Check') or counts.get('Biggoron Membership Card'))
    wallet_level = max(0, int(counts.get('Progressive Wallet', 0) or 0))
    raw_rupees = counts.get('Rupees', counts.get('Rupee'))
    has_rupees = isinstance(raw_rupees, (int, float)) and not isinstance(raw_rupees, bool)
    rupees = max(0, int(raw_rupees or 0)) if has_rupees else 0
    enabled = bool(opts.get('multi_piece_forging') or tracked_components or tracked_recipes or held_components or any(
        counts.get(f'RandoCraft.{r.id}') for r in forging.RECIPES
    ))

    recipe_rows = []
    medigoron_recipes = []
    biggoron_recipes = []
    ready_to_forge = []
    in_progress_med = []
    in_progress_big = []
    in_progress_recipes = []
    forged_recipes = []
    crafted_recipes = []
    ready_recipes = []

    for recipe in target_recipes:
        forged = bool(counts.get(f'RandoCraft.{recipe.id}'))
        comp_rows = []
        owned_count = 0
        for part in recipe.parts:
            owned = bool(int(counts.get(part.name, 0) or counts.get(part.actor, 0) or 0) > 0)
            if owned:
                owned_count += 1
            comp_rows.append({
                'name': part.name,
                'actor': part.actor,
                'owned': owned,
                'icon': forging_component_icon(part.actor),
            })
        total_count = len(comp_rows)
        all_parts = (total_count > 0 and owned_count >= total_count)
        cost = forging.recipe_cost(recipe, cost_tier)
        w_tier = forging.wallet_tier(cost)
        w_label = _WALLET_LABELS.get(w_tier, f'Wallet {w_tier}')
        wallet_ready = wallet_level >= w_tier
        rupees_ready = (not has_rupees) or (rupees >= cost)
        need_membership = (recipe.smithy == 'biggoron' and membership_required)
        membership_ready = (not need_membership) or membership_card

        prereq_label = None
        prereq_met = True
        if recipe.prereq is not None:
            p_item, p_count = recipe.prereq
            prereq_label = f'{p_item} x{p_count}' if p_count > 1 else str(p_item)
            prereq_met = int(counts.get(p_item, 0) or 0) >= int(p_count)

        waiting_reasons = []
        if not wallet_ready:
            waiting_reasons.append(w_label)
        if not rupees_ready:
            waiting_reasons.append(f'Need {cost}r (have {rupees}r)')
        if not membership_ready:
            waiting_reasons.append('Membership Card')
        if not prereq_met and prereq_label:
            waiting_reasons.append(prereq_label)

        ready_now = (not forged) and all_parts and not waiting_reasons
        if forged:
            status = 'forged'
            status_note = 'Forged'
        elif all_parts:
            status = 'ready'
            status_note = 'Ready to forge!' if ready_now else ('Needs ' + ', '.join(waiting_reasons))
        elif owned_count > 0:
            status = 'in_progress'
            status_note = f'{owned_count}/{total_count} parts'
        else:
            status = 'unstarted'
            status_note = f'0/{total_count} parts'

        rec_icons = forging_recipe_icons(recipe.id)
        row = {
            'id': recipe.id,
            'label': recipe.label,
            'ap_item': recipe.ap_item,
            'category': recipe.category,
            'smithy': recipe.smithy,
            'smithy_label': _SMITHY_LABELS.get(recipe.smithy, recipe.smithy.title()),
            'smithy_icon': SMITHY_ICONS.get(recipe.smithy, 'Forge_Medigoron'),
            'icon': rec_icons[0] if rec_icons else '',
            'icon_candidates': rec_icons,
            'cost': cost,
            'wallet_tier': w_tier,
            'wallet_label': w_label,
            'wallet_ready': wallet_ready,
            'membership_required': need_membership,
            'membership_ready': membership_ready,
            'prereq_label': prereq_label,
            'prereq_met': prereq_met,
            'owned_count': owned_count,
            'total_count': total_count,
            'components': comp_rows,
            'all_parts': all_parts,
            'forged': forged,
            'ready_now': ready_now,
            'waiting_reasons': waiting_reasons,
            'status': status,
            'status_note': status_note,
            'bonus_badges': _FORGING_BONUS_BADGES.get(recipe.id, ()),
        }
        recipe_rows.append(row)
        if recipe.smithy == 'medigoron':
            medigoron_recipes.append(row)
        else:
            biggoron_recipes.append(row)

        if forged:
            crafted_recipes.append(recipe.id)
            forged_recipes.append(row)
        elif all_parts:
            ready_recipes.append(recipe.label)
            ready_to_forge.append(row)
        elif owned_count > 0:
            in_progress_recipes.append(row)
            if recipe.smithy == 'medigoron':
                in_progress_med.append(row)
            else:
                in_progress_big.append(row)

    ready_to_forge.sort(key=lambda r: (0 if r['ready_now'] else 1, 0 if r['smithy'] == 'medigoron' else 1, r['label']))
    in_progress_recipes.sort(key=lambda r: (-(r['owned_count'] / max(1, r['total_count'])), r['smithy'], r['label']))
    ready_now_count = sum(1 for r in ready_to_forge if r['ready_now'])
    waiting_ready_count = len(ready_to_forge) - ready_now_count

    return {
        'enabled': enabled,
        'held_components': held_components,
        'held_count': len(held_components),
        'total_components': sum(len(r.parts) for r in target_recipes) if enabled else 0,
        'tracked_components': tracked_components,
        'crafted_recipes': crafted_recipes,
        'crafted_count': len(crafted_recipes),
        'total_recipes': len(target_recipes) if enabled else 0,
        'ready_recipes': ready_recipes,
        'ready_to_forge': ready_to_forge,
        'ready_now_count': ready_now_count,
        'waiting_ready_count': waiting_ready_count,
        'in_progress': {
            'medigoron': in_progress_med,
            'biggoron': in_progress_big,
        },
        'in_progress_recipes': in_progress_recipes,
        'forged_recipes': forged_recipes,
        'medigoron_recipes': medigoron_recipes,
        'biggoron_recipes': biggoron_recipes,
        'membership_card': membership_card,
        'membership_required': membership_required,
        'membership_icon_candidates': MEMBERSHIP_CARD_ICONS,
        'smithy_icons': dict(SMITHY_ICONS),
        'wallet_tier': wallet_level,
        'wallet_label': _WALLET_LABELS.get(min(2, wallet_level), f'Wallet {wallet_level}'),
        'rupees': rupees,
        'cost_tier': cost_tier,
        'recipes': recipe_rows,
    }


def overlay_model(counts, readable, tracked, checks, states, keys=None, dungeon_items=None, *, current_area=None, current_age=None, options=None, dpad=None):
    norm_counts = dict(counts or {})
    if norm_counts.get("Echo Gem") and not norm_counts.get("Stone of Agony"):
        norm_counts["Stone of Agony"] = norm_counts["Echo Gem"]
    if norm_counts.get("Goggles of Truth") and not norm_counts.get("Lens of Truth"):
        norm_counts["Lens of Truth"] = norm_counts["Goggles of Truth"]
    counts = norm_counts
    model = _raw_overlay_model(counts, readable, tracked, checks, states, keys, dpad=dpad) if keys is not None else _raw_overlay_model(counts, readable, tracked, checks, states, dpad=dpad)
    b_cnt = max(0, min(5, int((counts or {}).get("Bottle", 0) or 0)))
    if isinstance(model, dict):
        model["bottle_count"] = b_cnt
        model["skulltulas"] = max(0, int((counts or {}).get("Gold Skulltula Token", 0) or 0))
        model["rupees"] = max(0, int((counts or {}).get("Rupees", (counts or {}).get("Rupee", 0)) or 0))
        if "Heart Pieces" in (counts or {}):
            hp_val = max(0, int((counts or {}).get("Heart Pieces", 0) or 0)) % 4
        else:
            hp_val = max(0, int((counts or {}).get("Piece of Heart", 0) or 0)) % 4
        model["heart_pieces"] = hp_val
        hearts_n = max(3, int(model.get("hearts") or 3))
        max_life = max(hearts_n * 4, int((counts or {}).get("MaxLife", 0) or 0))
        if "CurrentLife" in (counts or {}):
            cur_life = max(0, min(max_life, int((counts or {}).get("CurrentLife", 0) or 0)))
        else:
            cur_life = max_life
        magic_lvl = max(0, min(2, int((counts or {}).get("Magic Meter", 0) or 0)))
        max_mp = int((counts or {}).get("MaxMP", 0) or 0)
        if max_mp <= 0:
            max_mp = 96 if magic_lvl >= 2 else (48 if magic_lvl == 1 else 0)
        if "CurrentMP" in (counts or {}):
            cur_mp = max(0, min(max_mp, int((counts or {}).get("CurrentMP", 0) or 0))) if max_mp > 0 else 0
        else:
            cur_mp = max_mp
        model["life"] = cur_life
        model["max_life"] = max_life
        model["magic"] = cur_mp
        model["max_magic"] = max_mp
        model["magic_level"] = magic_lvl
        model["double_defense"] = bool((counts or {}).get("Double Defense", 0))
        fg_summary = forging_overlay_summary(counts, tracked, options=options)
        if fg_summary["enabled"]:
            model["forging"] = fg_summary
        area_name = str(current_area or "").strip()
        age_clean = str(current_age or "").strip().casefold()
        if age_clean not in ("child", "adult"):
            age_clean = ""
        a_now, a_avail, a_done, a_total = compute_area_check_counts(checks, states, area_name, age_clean)
        ac_payload = {
            "area": area_name,
            "available": a_avail,
            "remaining": max(0, a_total - a_done),
            "done": a_done,
            "total": a_total,
        }
        if age_clean:
            ac_payload["age"] = age_clean
            ac_payload["available_now"] = a_now
        model["area_checks"] = ac_payload
        bottle_icons = set(ICONS.get("Bottle", ("Item_Bottle",))) if "ICONS" in globals() else {"Item_Bottle"}
        for val in model.values():
            if not isinstance(val, list):
                continue
            rows = val if (val and isinstance(val[0], list)) else [val]
            for row in rows:
                if not isinstance(row, list):
                    continue
                for cell in row:
                    if not isinstance(cell, dict):
                        continue
                    is_btl = (
                        cell.get("item") == "Bottle"
                        or cell.get("name") == "Bottle"
                        or cell.get("label") in ("Bottle", "Btl")
                        or cell.get("icon") in bottle_icons
                    )
                    if is_btl:
                        cell["bottle_count"] = b_cnt
                        if "level" in cell:
                            cell["level"] = b_cnt
                        if "count" in cell and b_cnt > 0:
                            cell["count"] = b_cnt
                        if "owned" in cell:
                            cell["owned"] = b_cnt > 0
                        if "badge" in cell and b_cnt > 0:
                            cell["badge"] = str(b_cnt)
                        if "text" in cell and b_cnt > 0:
                            cell["text"] = str(b_cnt)
    if isinstance(model, dict):
        if dungeon_items is not None:
            d_list = []
            for entry in dungeon_items:
                d = dict(entry)
                d.setdefault("abbr", KEY_ABBR.get(d.get("dungeon", ""), str(d.get("dungeon", ""))[:2].upper()))
                d_list.append(d)
            model["dungeons"] = d_list
        else:
            model["dungeons"] = [
                {
                    "folder": "",
                    "dungeon": k["dungeon"],
                    "abbr": k["abbr"],
                    "label": k["dungeon"],
                    "era": "child" if k["abbr"] in ("DT", "DC", "JB", "BW") else "adult",
                    "small": k["small"],
                    "small_complete": (k["small"] is None) or (k["small"][0] >= k["small"][1]),
                    "keyring_enabled": False,
                    "keyring_collected": False,
                    "boss": k["boss"],
                    "map": None,
                    "compass": None,
                    "complete": bool(k.get("complete")),
                }
                for k in (model.get("keys") or ())
            ]
    return model

