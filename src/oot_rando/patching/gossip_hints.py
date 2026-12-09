"""Dynamic Gossip Stone stall hints (time-gated 1/2/3-stage progression guidance).

When ``gossip_stall_hints`` is enabled (``'one_stage'``, ``'two_stage'``, or
``'three_stage'``):

1. ``Sequence/MainUpdate.module.ainb`` increments saved ``Float``
   ``RandoHint.StallTicks`` every active unpaused gameplay frame via
   ``SeqQueryGetGameFrameStepRate`` (``30.0`` units/sec = ``1800.0`` units per
   real minute of active gameplay, independent of 30/60/120/240 FPS), capped at
   ``500000.0`` via ``Element_F32Selector``.
2. One-shot progression latch watchers in ``MainUpdate.module.ainb`` monitor the
   seed's ordered progression steps (shuffled playthrough key items and required
   story triggers). Whenever a progression step newly completes, its saved
   ``RandoHint.Seen.<idx>`` flag latches ``True`` and ``RandoHint.StallTicks``
   resets to ``0.0``. Opening unrelated filler chests or collecting rupees does
   not reset the stall timer.
3. ``Event/EventFlow/GossipStone.bfevfl.zs`` evaluates ready story triggers
   (when Link already holds their prerequisite items) followed by sphere-ordered
   playthrough key-item checks:
   - On a newly encountered stuck step ``k`` (``RandoHint.ActiveStep != k``),
     requires ``RandoHint.StallTicks >= gossip_stall_minutes * 1800.0`` to
     unlock Stage 1 (sets ``ActiveStep = k``, ``Stage = 1``, ``StallTicks = 0.0``).
   - On the same stuck step ``k`` (``RandoHint.ActiveStep == k``), re-consulting
     before the follow-up timer repeats the highest already-unlocked stage for
     step ``k``; once ``RandoHint.StallTicks`` reaches the follow-up threshold
     (half or full stall timer), advances ``Stage`` up to ``max_stage`` (1, 2,
     or 3) and resets ``StallTicks = 0.0``.
   - Supports both ``gossip_stall_mask == 'none'`` (Child & Adult Link can read
     all 83 Gossip Stones directly) and ``gossip_stall_mask == 'mask_of_truth'``
     (retains vanilla Mask of Truth requirement).
"""
from __future__ import annotations

import copy
import textwrap

from oot_rando.catalog.keys import DUNGEON_FOLDER
from oot_rando.catalog.souls import soul_actor
from oot_rando.formats import byml_codec, msbt
from oot_rando.formats.inspect_resources import sarc
from oot_rando.game.tracking_metadata import (
    add_saved_flags,
    add_saved_floats,
    add_saved_ints,
    reward_label,
)
from oot_rando.logic import rando_options
from oot_rando.patching.ap_mailbox import WATCHER_GROUP, ainb_input, ainb_to_binary
from oot_rando.patching.progressive import FlowEditor, applied_flag, link

GOSSIP_FLOW = 'GossipStone'
GOSSIP_FLOW_PATH = 'Event/EventFlow/GossipStone.bfevfl.zs'
GOSSIP_MSG_FILE = 'EventFlowMsg/GossipStone.msbt'
MAIN_UPDATE = 'Sequence/MainUpdate.module.ainb'

STALL_TICKS_FLOAT = 'RandoHint.StallTicks'
ACTIVE_STEP_INT = 'RandoHint.ActiveStep'
STAGE_INT = 'RandoHint.Stage'
SEEN_PREFIX = 'RandoHint.Seen.'

TICKS_PER_MINUTE = 1800.0
MAX_STALL_TICKS = 500000.0

# Vanilla EventFlowMsg/GossipStone.msbt telepathic wobble-voice control prefix.
GOSSIP_VOICE_PREFIX = (
    b'\x0e\x00\x00\x03\x00\x02\x00\x01\x00'
    b'\x0e\x00\x00\x02\x00\x02\x00P\x00'
    b'\x0e\x03\x00\x00\x00\x03\x00\x0f\x00\x00'
)

STAGE_COUNTS = {
    'off': 0,
    'one_stage': 1,
    'two_stage': 2,
    'three_stage': 3,
}

# Verified saved GameData Bool flags for singleton progression items when placed on
# sources without their own RandoCheck.* tracking_flag (freestanding / skulltula / bossheart).
SINGLETON_IS_GET_FLAGS = {
    'Stone of Agony': 'IsGet.Item_AgonyStone',
    'Fire Arrows': 'IsGet.Item_Arrow_Fire',
    'Ice Arrows': 'IsGet.Item_Arrow_Ice',
    'Light Arrows': 'IsGet.Item_Arrow_Light',
    'Boomerang': 'IsGet.Item_Boomerang',
    'Bottle': 'IsGet.Item_Bottle',
    'Rutos Letter': 'IsGet.Item_Bottle_Letter',
    'Bottle with Milk': 'IsGet.Item_Bottle_Milk',
    'Dins Fire': 'IsGet.Item_DinFire',
    'Double Defense': 'IsGet.Item_FairyBless_DefenseDouble',
    'Farores Wind': 'IsGet.Item_FaroreWind',
    'Lens of Truth': 'IsGet.Armor_GlassTruth',
    'Megaton Hammer': 'IsGet.Item_Hammer',
    'Iron Boots': 'IsGet.Armor_Adult_HeavyBoot',
    'Hover Boots': 'IsGet.Armor_Adult_HoverBoot',
    'Fire Medallion': 'IsGet.Item_Medal_Fire',
    'Forest Medallion': 'IsGet.Item_Medal_Forest',
    'Light Medallion': 'IsGet.Item_Medal_Light',
    'Shadow Medallion': 'IsGet.Item_Medal_Shadow',
    'Spirit Medallion': 'IsGet.Item_Medal_Spirit',
    'Water Medallion': 'IsGet.Item_Medal_Water',
    'Eponas Song': 'IsGet.Item_Melody_EponaSong',
    'Bolero of Fire': 'IsGet.Item_Melody_FireBolero',
    'Minuet of Forest': 'IsGet.Item_Melody_ForestMinuet',
    'Prelude of Light': 'IsGet.Item_Melody_LightPrelude',
    'Sarias Song': 'IsGet.Item_Melody_SariaSong',
    'Nocturne of Shadow': 'IsGet.Item_Melody_ShadowNocturne',
    'Requiem of Spirit': 'IsGet.Item_Melody_SpiritRequiem',
    'Song of Storms': 'IsGet.Item_Melody_StormSong',
    'Suns Song': 'IsGet.Item_Melody_SunSong',
    'Song of Time': 'IsGet.Item_Melody_TimeSong',
    'Serenade of Water': 'IsGet.Item_Melody_WaterSerenade',
    'Zeldas Lullaby': 'IsGet.Item_Melody_ZeldaLullaby',
    'Nayrus Love': 'IsGet.Item_NayruLove',
    'Fairy Ocarina': 'IsGet.Item_Ocarina_Fairy',
    'Ocarina of Time': 'IsGet.Item_Ocarina_Time',
    'Mirror Shield': 'IsGet.Weapon_Shield_Mirror',
    'Goron Ruby': 'IsGet.Item_Stone_Fire',
    'Kokiri Emerald': 'IsGet.Item_Stone_Forest',
    'Zora Sapphire': 'IsGet.Item_Stone_Water',
    'Biggoron Sword': 'IsGet.Weapon_Sword_Biggoron',
    'Kokiri Sword': 'IsGet.Weapon_Sword_Kokiri',
    'Gerudo Membership Card': 'IsGet.Item_Token_Gerudo',
    'Zeldas Letter': 'IsGet.Item_ZeldaLetter',
    'Goron Tunic': 'IsGet.Armor_Adult_Goron',
    'Zora Tunic': 'IsGet.Armor_Adult_Zora',
    'Deku Shield': 'IsGet.Weapon_Shield_Deku',
    'Hylian Shield': 'IsGet.Weapon_Shield_Hylian',
}

SOURCE_PHRASES_EN = {
    'chest': 'inside a treasure chest',
    'freestanding': 'lying out in the open',
    'pots': 'hidden inside a pot',
    'crates': 'hidden inside a wooden crate',
    'rocks': 'beneath a rock or boulder',
    'bushes': 'hidden in the grass or bushes',
    'trees': 'perched up in a tree',
    'beehives': 'inside a beehive',
    'npc': 'held by someone waiting to help',
    'quest': 'granted through a quest or encounter',
    'shop': 'for sale inside a shop',
    'scrub': 'sold by a Business Scrub',
    'cow': 'kept by a friendly cow',
    'song': 'taught where a melody is shared',
    'fairy': 'blessed at a Great Fairy Fountain',
    'boss': 'guarded by a dungeon boss',
    'bossheart': 'dropped by a dungeon boss',
    'skulltula': 'carried by a Gold Skulltula',
    'gerudo_card': 'earned by freeing the carpenters',
    'master_sword': 'resting at the Pedestal of Time',
}

SOURCE_PHRASES_FR = {
    'chest': 'dans un coffre au trésor',
    'freestanding': 'posé bien en vue',
    'pots': 'caché dans une jarre',
    'crates': 'caché dans une caisse en bois',
    'rocks': 'sous un rocher',
    'bushes': 'caché dans les hautes herbes',
    'trees': 'perché dans un arbre',
    'beehives': 'dans une ruche',
    'npc': "détenu par quelqu'un prêt à aider",
    'quest': "offert lors d'une rencontre importante",
    'shop': 'en vente dans une boutique',
    'scrub': 'vendu par une peste marchande',
    'cow': 'gardé par une vache amicale',
    'song': 'enseigné là où résonne une mélodie',
    'fairy': 'accordé par une Grande Fée',
    'boss': 'gardé par un boss de donjon',
    'bossheart': 'laissé par un boss de donjon',
    'skulltula': 'porté par une Skulltula dorée',
    'gerudo_card': 'obtenu en libérant les charpentiers',
    'master_sword': 'au Piédestal du Temps',
}

TRIAL_MEDALLION_FLAGS = {
    'Forest': 'IsGet.Item_Medal_Forest',
    'Fire': 'IsGet.Item_Medal_Fire',
    'Water': 'IsGet.Item_Medal_Water',
    'Shadow': 'IsGet.Item_Medal_Shadow',
    'Spirit': 'IsGet.Item_Medal_Spirit',
    'Light': 'IsGet.Item_Medal_Light',
}

TRIAL_NAMES_FR = {
    'Forest': 'de la Forêt',
    'Fire': 'du Feu',
    'Water': "de l'Eau",
    'Shadow': "de l'Ombre",
    'Spirit': "de l'Esprit",
    'Light': 'de la Lumière',
}

NON_PROGRESSION_HINT_ITEMS = frozenset({
    'Heart Container',
    'Piece of Heart',
    'Piece of Heart (Treasure Chest Game)',
    'Double Defense',
    'Nayrus Love',
    'Biggoron Sword',
})

PROGRESSIVE_NEEDED_TIERS: dict[str, tuple[str, ...]] = {
    'Bow': ('IsGet.Weapon_Range_Bow',),
    'Bomb Bag': ('IsGet.Item_BombBag_Small',),
    'Slingshot': ('IsGet.Weapon_Range_SlingShot',),
    'Magic Meter': ('IsGet.Item_FairyBless_MP',),
    'Ocarina': ('IsGet.Item_Ocarina_Fairy',),
    'Progressive Hookshot': ('IsGet.Item_Hookshot', 'IsGet.Item_Longshot'),
    'Progressive Strength Upgrade': (
        'IsGet.Armor_Child_Gauntlet_Goron',
        'IsGet.Armor_Adult_Gauntlet_Silver',
        'IsGet.Armor_Adult_Gauntlet_Gold',
    ),
    'Progressive Scale': ('IsGet.Item_Scale_Silver', 'IsGet.Item_Scale_Gold'),
    'Progressive Wallet': ('IsGet.Item_Wallet_Medium', 'IsGet.Item_Wallet_Large'),
}

SKULLTULA_REWARD_THRESHOLDS = (
    ('npc#Kak 10 Gold Skulltula Reward', 10),
    ('npc#Kak 20 Gold Skulltula Reward', 20),
    ('npc#Kak 30 Gold Skulltula Reward', 30),
    ('npc#Kak 40 Gold Skulltula Reward', 40),
    ('npc#Kak 50 Gold Skulltula Reward', 50),
)


def enabled(options: dict | None) -> bool:
    if not isinstance(options, dict):
        return False
    mode = rando_options.stored_value(options, 'gossip_stall_hints')
    return STAGE_COUNTS.get(mode, 0) > 0


def config_from_options(options: dict | None) -> dict:
    opts = options or {}
    mode = rando_options.stored_value(opts, 'gossip_stall_hints')
    minutes = int(rando_options.stored_value(opts, 'gossip_stall_minutes'))
    minutes = max(20, min(60, minutes))
    followup = rando_options.stored_value(opts, 'gossip_stall_followup')
    mask = rando_options.stored_value(opts, 'gossip_stall_mask')
    first_ticks = float(minutes) * TICKS_PER_MINUTE
    followup_ticks = first_ticks * (0.5 if followup == 'half' else 1.0)
    return {
        'mode': mode,
        'max_stage': STAGE_COUNTS.get(mode, 0),
        'minutes': minutes,
        'followup': followup,
        'mask': mask,
        'first_ticks': first_ticks,
        'followup_ticks': followup_ticks,
    }


def _wrap_gossip(text: str, width: int = 54) -> str:
    lines: list[str] = []
    for para in text.split('\n'):
        wrapped = textwrap.wrap(para.strip(), width=width, break_long_words=False, break_on_hyphens=False)
        lines.extend(wrapped or [''])
    return '\n'.join(lines)


def _item_flag(ap_item: str, actor: str, gid: str, progressive_tokens: dict[str, str]) -> tuple[str, str] | None:
    if gid in progressive_tokens:
        return ('bool', applied_flag(progressive_tokens[gid]))
    if ap_item.startswith('Small Key Ring (') and ap_item.endswith(')'):
        dungeon = ap_item[len('Small Key Ring ('):-1]
        folder = DUNGEON_FOLDER.get(dungeon)
        if folder:
            return ('bool', f'RandoKeyRing.{folder}')
    if ap_item.startswith('Boss Key (') and ap_item.endswith(')'):
        dungeon = ap_item[len('Boss Key ('):-1]
        folder = DUNGEON_FOLDER.get(dungeon)
        if folder:
            return ('bool', f'DungeonInfo.{folder}.IsGetBossKey')
    if ap_item.startswith('Soul ('):
        return ('bool', 'IsGet.' + soul_actor(ap_item))
    if ap_item == 'Master Sword':
        clean = actor.removeprefix('Obj_Rando_').removeprefix('Obj_RandoWater_').removeprefix('Shop_Rando_')
        if clean == 'Item_Rando_MasterSword':
            return ('bool', 'IsGet.Item_Rando_MasterSword')
        return ('bool', 'IsGet.Weapon_Sword_Master')
    flag = SINGLETON_IS_GET_FLAGS.get(ap_item)
    if flag:
        return ('bool', flag)
    return None


def _bridge_prereqs(options: dict) -> list[tuple[str, str]]:
    bridge = rando_options.stored_value(options, 'bridge')
    if bridge == 'vanilla':
        return [('bool', 'IsGet.Item_Medal_Shadow'), ('bool', 'IsGet.Item_Medal_Spirit')]
    medals = [('bool', flag) for flag in TRIAL_MEDALLION_FLAGS.values()]
    if bridge == 'medallions':
        return medals
    if bridge == 'dungeons':
        return medals + [
            ('bool', 'IsGet.Item_Stone_Forest'),
            ('bool', 'IsGet.Item_Stone_Fire'),
            ('bool', 'IsGet.Item_Stone_Water'),
        ]
    return medals


def _stone_prereqs(mode: str) -> list[tuple[str, str]]:
    if mode == 'all':
        return [
            ('bool', 'IsGet.Item_Stone_Forest'),
            ('bool', 'IsGet.Item_Stone_Fire'),
            ('bool', 'IsGet.Item_Stone_Water'),
        ]
    if mode == 'vanilla':
        return [
            ('bool', 'IsGet.Item_Stone_Fire'),
            ('bool', 'IsGet.Item_Stone_Water'),
        ]
    return []


def _story_steps(options: dict, open_forest: bool, required_trials: list[str] | tuple[str, ...]) -> tuple[list[dict], list[dict]]:
    """Return ``(gated_story_steps, early_castle_steps)``.

    ``gated_story_steps`` have explicit item prerequisites (for example holding
    Zelda's Letter before opening Kakariko Gate) and are checked first so a
    player who already holds the required item is immediately guided to trigger
    the story event. ``early_castle_steps`` has Child Hyrule Castle when no item
    prerequisite applies.
    """
    gated: list[dict] = []
    early_castle: list[dict] = []
    starting_age = rando_options.stored_value(options, 'starting_age')
    skip_zelda = bool(rando_options.stored_value(options, 'skip_child_zelda'))

    if starting_age == 'child' and not skip_zelda:
        castle_prereqs: list[tuple[str, str]] = []
        if not open_forest:
            castle_prereqs.append(('boolexp', 'Get_StoneOfForest_IsCompleted_Exp'))
        early_castle.append({
            'kind': 'story',
            'key': 'story_child_zelda',
            'done_kind': 'boolexp',
            'done_flag': 'Goto_HyruleCastle_IsCompleted_Exp',
            'prereqs': castle_prereqs,
            'prereq_any': [],
            'en': (
                'They say a fateful meeting awaits within Hyrule Castle...',
                'They say sneaking past the courtyard guards in Hyrule Castle leads to someone waiting to meet you...',
                'Sneak into Hyrule Castle Courtyard as a child and speak with Princess Zelda to advance the story.',
            ),
            'fr': (
                'On raconte qu’une rencontre décisive vous attend au Château d’Hyrule...',
                'On raconte qu’en déjouant les gardes de la cour du Château d’Hyrule, une audience royale vous attend...',
                'Infiltrez la cour du Château d’Hyrule enfant et parlez à la Princesse Zelda pour faire avancer l’histoire.',
            ),
        })

    if rando_options.stored_value(options, 'open_kakariko') == 'closed':
        gated.append({
            'kind': 'story',
            'key': 'story_kakariko_gate',
            'done_kind': 'bool',
            'done_flag': 'Npc_Hylia_Soldier_003_GateOpen',
            'prereqs': [('bool', 'IsGet.Item_ZeldaLetter')],
            'prereq_any': [],
            'en': (
                'They say a guarded path in Kakariko Village awaits royal permission...',
                'They say the soldier watching the Death Mountain gate in Kakariko Village is waiting to read an official letter...',
                "Show Zelda's Letter to the gate guard at the top of Kakariko Village to open Death Mountain Trail.",
            ),
            'fr': (
                'On raconte qu’un passage gardé au Village Cocorico attend un laissez-passer royal...',
                'On raconte que le soldat gardant l’accès au Mont du Péril au Village Cocorico attend une lettre officielle...',
                'Montrez la Lettre de Zelda au garde en haut du Village Cocorico pour ouvrir le Chemin du Péril.',
            ),
        })

    if rando_options.stored_value(options, 'zora_fountain') == 'closed':
        gated.append({
            'kind': 'story',
            'key': 'story_king_zora',
            'done_kind': 'bool',
            'done_flag': 'HavePlayedEvent.Dm_Zora_0010',
            'prereqs': [('bool', 'IsGet.Item_Bottle_Letter')],
            'prereq_any': [],
            'en': (
                "They say someone of royal stature in Zora's Domain is anxious for news...",
                "They say King Zora on his throne in Zora's Domain will step aside once shown word of Princess Ruto...",
                "Present Ruto's Letter to King Zora in Zora's Domain to open the way to Zora's Fountain.",
            ),
            'fr': (
                'On raconte qu’un souverain au Domaine Zora attend impatiemment des nouvelles...',
                'On raconte que le Roi Zora sur son trône s’écartera lorsqu’on lui montrera un message de la Princesse Ruto...',
                'Présentez la Lettre de Ruto au Roi Zora au Domaine Zora pour ouvrir la Fontaine Zora.',
            ),
        })

    escape_stones = _stone_prereqs(rando_options.escape_requirement(options))
    escape_prereqs = [('boolexp', 'Goto_HyruleCastle_IsCompleted_Exp')] + escape_stones
    gated.append({
        'kind': 'story',
        'key': 'story_zelda_escape',
        'done_kind': 'bool',
        'done_flag': 'HavePlayedEvent.Dm_HrlField_0040',
        'prereqs': escape_prereqs,
        'prereq_any': [],
        'en': (
            'They say urgency stirs near the approach to Hyrule Castle in Hyrule Field...',
            'They say approaching the Hyrule Castle drawbridge with the Spiritual Stones triggers a fateful escape...',
            "Cross toward the Hyrule Castle drawbridge from Hyrule Field with your Spiritual Stones to trigger Zelda's escape.",
        ),
        'fr': (
            'On raconte que le destin s’agite aux abords du Château d’Hyrule dans la Plaine...',
            'On raconte qu’approcher du pont-levis du Château d’Hyrule avec les Pierres Ancestrales déclenche une fuite décisive...',
            'Approchez du pont-levis du Château d’Hyrule depuis la Plaine avec vos Pierres Ancestrales pour déclencher la fuite de Zelda.',
        ),
    })

    if starting_age == 'child' and not rando_options.stored_value(options, 'open_door_of_time'):
        dot_mode = rando_options.stored_value(options, 'door_of_time_requirement')
        dot_prereqs = [('bool', 'IsGet.Item_Melody_TimeSong')] + _stone_prereqs(dot_mode)
        gated.append({
            'kind': 'story',
            'key': 'story_door_of_time',
            'done_kind': 'boolexp',
            'done_flag': 'DoorOfTime_IsAfter_Step05_Exp',
            'prereqs': dot_prereqs,
            'prereq_any': [[('bool', 'IsGet.Item_Ocarina_Fairy'), ('bool', 'IsGet.Item_Ocarina_Time')]],
            'en': (
                'They say a sacred melody awaits within the Temple of Time...',
                'They say standing before the altar in the Temple of Time and playing an ancient song parts the stone door...',
                'Stand at the altar inside the Temple of Time and play the Song of Time to open the Door of Time.',
            ),
            'fr': (
                'On raconte qu’une mélodie sacrée résonne dans le Temple du Temps...',
                'On raconte que jouer un chant ancien devant l’autel du Temple du Temps ouvre la porte de pierre...',
                'Jouez le Chant du Temps devant l’autel du Temple du Temps pour ouvrir la Porte du Temps.',
            ),
        })

    if rando_options.stored_value(options, 'ganon_trials') != 'skip' and required_trials:
        base_trial_prereqs = _bridge_prereqs(options) + [
            ('bool', 'IsGet.Weapon_Range_Bow'),
            ('bool', 'IsGet.Item_Arrow_Light'),
        ]
        medallion_locked = bool(rando_options.stored_value(options, 'medallion_locked_trials'))
        for trial in required_trials:
            t_prereqs = list(base_trial_prereqs)
            if medallion_locked and trial in TRIAL_MEDALLION_FLAGS:
                flag_pair = ('bool', TRIAL_MEDALLION_FLAGS[trial])
                if flag_pair not in t_prereqs:
                    t_prereqs.append(flag_pair)
            if trial == 'Light':
                t_prereqs.append(('bool', 'IsGet.Armor_Adult_Gauntlet_Gold'))
            fr_trial = TRIAL_NAMES_FR.get(trial, trial)
            gated.append({
                'kind': 'story',
                'key': f'story_trial_{trial.lower()}',
                'done_kind': 'bool',
                'done_flag': f'InsideGanonCastle_Dungeon_BarrierRemove_{trial}',
                'prereqs': t_prereqs,
                'prereq_any': [[('bool', 'IsGet.Item_FairyBless_MP'), ('bool', 'IsGet.Item_FairyBless_MPDouble')]],
                'en': (
                    "They say a dark seal still lingers inside Ganon's Castle...",
                    f"They say the {trial} Trial chamber inside Ganon's Castle still binds the central tower barrier...",
                    f"Complete the {trial} Trial inside Ganon's Castle and shoot its core with a Light Arrow to dispel the barrier.",
                ),
                'fr': (
                    'On raconte qu’un sceau ténébreux subsiste dans le Château de Ganon...',
                    f'On raconte que l’épreuve {fr_trial} dans le Château de Ganon maintient encore la barrière centrale...',
                    f'Terminez l’épreuve {fr_trial} dans le Château de Ganon et tirez une Flèche de Lumière sur son noyau.',
                ),
            })

    return gated, early_castle


def reconstruct_tracking_flags(
    matches: dict[str, dict],
    seed_id: str,
    shuffled_ids: set[str],
    chest_records: list[dict] = (),
    cow_records: list[dict] = (),
    repeatables: list[dict] = (),
) -> dict[str, str]:
    """Deterministically reconstruct ``gid -> tracking_flag`` from seed spoiler/manifest records."""
    flags: dict[str, str] = {}
    for gid, entry in sorted(matches.items()):
        if entry.get('tracking_flag'):
            flags[gid] = entry['tracking_flag']
            continue
        event_variants = [v for v in entry.get('variants', ()) if 'event' in v]
        if not event_variants:
            continue
        if entry.get('source') == 'song' and gid not in shuffled_ids:
            continue
        if entry.get('native_flag'):
            flags[gid] = entry['native_flag']
        else:
            flags[gid] = 'RandoCheck.' + seed_id[:16] + '.' + gid
    for rec in repeatables or ():
        flags[rec['id']] = rec['flag']
    for rec in cow_records or ():
        flags[rec['id']] = rec['flag']
    for rec in chest_records or ():
        flags[rec['id']] = rec['flag']
    return flags


def plan_hint_steps(
    spoiler_rows: list[dict],
    checks_rows: list[dict],
    playthrough_rows: list[dict],
    tracking_flags_by_id: dict[str, str],
    progressive_tokens: dict[str, str],
    required_trials: list[str] | tuple[str, ...],
    options: dict,
    open_forest: bool,
) -> list[dict]:
    """Deterministically build the ordered progression hint steps from seed data."""
    region_by_id = {c['id']: c.get('region') or c.get('zone') or 'Hyrule' for c in checks_rows}
    playthrough_pairs: set[tuple[int, str]] = set()
    for sphere_row in playthrough_rows or ():
        sph = int(sphere_row.get('sphere', 0))
        for entry_text in sphere_row.get('items', ()):
            playthrough_pairs.add((sph, str(entry_text)))

    blue_fire_arrows = bool(rando_options.stored_value(options, 'blue_fire_arrows'))
    by_id = {r['id']: r for r in spoiler_rows}
    max_needed_tokens = 0
    for npc_gid, thresh in SKULLTULA_REWARD_THRESHOLDS:
        npc_row = by_id.get(npc_gid)
        if npc_row is None:
            continue
        npc_item = npc_row.get('ap_item') or npc_row.get('item', '')
        if (
            npc_item
            and npc_item not in NON_PROGRESSION_HINT_ITEMS
            and not npc_item.startswith(('Rupee', 'Rupees', 'Bombs (', 'Arrows (', 'Deku ', 'Ice Trap', 'Fake '))
            and (npc_item != 'Ice Arrows' or blue_fire_arrows)
        ):
            max_needed_tokens = max(max_needed_tokens, thresh)

    raw_candidates: list[tuple[int, str, str, dict]] = []
    for row in spoiler_rows:
        gid = row['id']
        sph = row.get('sphere')
        if sph is None:
            continue
        ap_item = row.get('ap_item') or row.get('item', '')
        if ap_item in NON_PROGRESSION_HINT_ITEMS:
            continue
        if ap_item == 'Ice Arrows' and not blue_fire_arrows:
            continue
        loc_name = row.get('location', gid)
        pair_label = f'{loc_name} : {ap_item}'
        if playthrough_pairs and (int(sph), pair_label) not in playthrough_pairs:
            continue
        raw_candidates.append((int(sph), loc_name, gid, row))

    raw_candidates.sort(key=lambda t: (t[0], t[1], t[2]))

    item_candidates: list[tuple[int, str, str, dict]] = []
    seen_singleton_flags: set[str] = set()
    prog_counts: dict[str, int] = {}
    bottle_count = 0
    bombchu_count = 0
    token_count = 0

    for sph_i, loc_name, gid, row in raw_candidates:
        ap_item = row.get('ap_item') or row.get('item', '')
        actor = row.get('reward_actor', row.get('actor', ''))
        satisfied_flags: list[str] = []
        min_tokens = 0

        if ap_item in PROGRESSIVE_NEEDED_TIERS:
            tiers = PROGRESSIVE_NEEDED_TIERS[ap_item]
            idx_tier = prog_counts.get(ap_item, 0)
            if idx_tier >= len(tiers):
                continue
            prog_counts[ap_item] = idx_tier + 1
            satisfied_flags.append(tiers[idx_tier])
            if ap_item == 'Ocarina':
                satisfied_flags.append('IsGet.Item_Ocarina_Time')
        elif ap_item in ('Bottle', 'Bottle with Milk'):
            if bottle_count >= 1:
                continue
            bottle_count += 1
            satisfied_flags.extend(['IsGet.Item_Bottle', 'IsGet.Item_Bottle_Milk'])
        elif ap_item.startswith('Bombchus ('):
            if bombchu_count >= 1:
                continue
            bombchu_count += 1
        elif ap_item == 'Gold Skulltula Token':
            if token_count >= max_needed_tokens:
                continue
            token_count += 1
            min_tokens = token_count

        if gid in tracking_flags_by_id:
            done_kind, done_flag = ('bool', tracking_flags_by_id[gid])
        elif satisfied_flags:
            done_kind, done_flag = ('bool', satisfied_flags[0])
        else:
            resolved = _item_flag(ap_item, actor, gid, progressive_tokens)
            if resolved is None:
                continue
            done_kind, done_flag = resolved
            if done_flag in seen_singleton_flags:
                continue
            seen_singleton_flags.add(done_flag)

        extra_skip_flags = [f for f in satisfied_flags if f != done_flag]
        region = region_by_id.get(gid, 'Hyrule')
        source = row.get('source', 'chest')
        src_en = SOURCE_PHRASES_EN.get(source, 'hidden nearby')
        src_fr = SOURCE_PHRASES_FR.get(source, 'caché dans les environs')
        nice_item = reward_label(ap_item, actor)
        step = {
            'kind': 'item',
            'key': f'check_{gid}',
            'id': gid,
            'sphere': sph_i,
            'region': region,
            'location': loc_name,
            'item': nice_item,
            'ap_item': ap_item,
            'source': source,
            'done_kind': done_kind,
            'done_flag': done_flag,
            'satisfied_flags': extra_skip_flags,
            'min_tokens': min_tokens,
            'prereqs': [],
            'prereq_any': [],
            'en': (
                f'They say something vital to your quest rests in {region}, {src_en}...',
                f'They say a key to your destiny awaits at {loc_name}...',
                f'They say {nice_item} can be found at {loc_name}.',
            ),
            'fr': (
                f'On raconte qu’un trésor essentiel repose dans {region}, {src_fr}...',
                f'On raconte qu’une clé de votre destin vous attend à {loc_name}...',
                f'On raconte que {nice_item} se trouve à {loc_name}.',
            ),
        }
        item_candidates.append((sph_i, loc_name, gid, step))

    item_candidates.sort(key=lambda t: (t[0], t[1], t[2]))
    ordered_items = [t[3] for t in item_candidates]

    gated_story, early_castle = _story_steps(options, open_forest, required_trials)

    # Interleave early_castle right after sphere 0 items (or at start when open_forest is True
    # and sphere 0 has no Kokiri blocking items) while keeping gated story triggers first so
    # holding their prerequisite item immediately surfaces the story action.
    combined: list[dict] = list(gated_story)
    if early_castle:
        sphere0 = [s for s in ordered_items if s['sphere'] == 0]
        later = [s for s in ordered_items if s['sphere'] > 0]
        combined.extend(sphere0)
        combined.extend(early_castle)
        combined.extend(later)
    else:
        combined.extend(ordered_items)

    steps: list[dict] = []
    for idx, raw_step in enumerate(combined, start=1):
        entry = dict(raw_step)
        entry['step_index'] = idx
        entry['seen_flag'] = f'{SEEN_PREFIX}{idx}'
        entry['labels'] = (
            f'RandoHint_S{idx}_1',
            f'RandoHint_S{idx}_2',
            f'RandoHint_S{idx}_3',
        )
        steps.append(entry)
    return steps


def saved_gamedata_entries(steps: list[dict]) -> tuple[dict[str, bool], dict[str, int], dict[str, float]]:
    """Return ``(bools, ints, floats)`` to register in ``GameDataList``."""
    bools = {step['seen_flag']: False for step in steps}
    ints = {ACTIVE_STEP_INT: 0, STAGE_INT: 0}
    floats = {STALL_TICKS_FLOAT: 0.0}
    return bools, ints, floats


def register_gamedata(raw_gamedata: bytes, steps: list[dict]) -> bytes:
    bools, ints, floats = saved_gamedata_entries(steps)
    out = add_saved_flags(raw_gamedata, bools)
    out = add_saved_ints(out, ints)
    out = add_saved_floats(out, floats)
    return out


def message_labels(steps: list[dict], cfg: dict, language: str) -> dict[str, str]:
    is_fr = language.endswith('fr')
    mins = cfg['minutes']
    follow_mins = max(1, mins // 2) if cfg['followup'] == 'half' else mins
    labels: dict[str, str] = {}
    if is_fr:
        labels['RandoHint_NotYet'] = _wrap_gossip(
            f"L'esprit de la pierre sommeille encore...\n"
            f"Revenez si votre quête stagne pendant {mins} minutes."
        )
        labels['RandoHint_AllClear'] = _wrap_gossip(
            'On raconte que le héros possède déjà tout ce qu’il faut\n'
            'pour accomplir son destin et affronter Ganon...'
        )
    else:
        labels['RandoHint_NotYet'] = _wrap_gossip(
            f"The stone's vision has not yet awakened...\n"
            f'Return once your journey stalls for {mins} minutes.'
        )
        labels['RandoHint_AllClear'] = _wrap_gossip(
            'They say the hero already holds everything needed\n'
            'to fulfill destiny and confront the King of Evil...'
        )

    max_stage = cfg['max_stage']
    for step in steps:
        t1, t2, t3 = step['fr' if is_fr else 'en']
        l1, l2, l3 = step['labels']
        if max_stage >= 2:
            suffix = (
                f'\n(Plus précis après {follow_mins} min sans progrès.)'
                if is_fr
                else f'\n(Clearer vision if still stuck for {follow_mins}m.)'
            )
        else:
            suffix = ''
        labels[l1] = _wrap_gossip(t1) + suffix
        if max_stage >= 2:
            suffix2 = (
                f'\n(Révélation complète après {follow_mins} min.)'
                if (is_fr and max_stage >= 3)
                else (f'\n(Full reveal if still stuck for {follow_mins}m.)' if max_stage >= 3 else '')
            )
            labels[l2] = _wrap_gossip(t2) + suffix2
        if max_stage >= 3:
            labels[l3] = _wrap_gossip(t3)
    return labels


def patch_mals_archive(raw_archive: bytes, language: str, steps: list[dict], cfg: dict) -> bytes:
    files = dict(sarc(raw_archive))
    if GOSSIP_MSG_FILE not in files:
        raise ValueError('GossipStone messages missing from Mals archive: ' + language)
    msg = msbt.load(files[GOSSIP_MSG_FILE])
    for label, text in sorted(message_labels(steps, cfg, language).items()):
        payload = GOSSIP_VOICE_PREFIX + text.encode('utf-8') + b'\0'
        if label in msg.labels:
            msg.texts[msg.labels[label]] = payload
        else:
            msg.labels[label] = len(msg.texts)
            msg.texts.append(payload)
    files[GOSSIP_MSG_FILE] = msbt.dump(msg)
    return byml_codec.build_sarc(files)


def _talk_params(label: str) -> dict:
    return {
        'IsWaitEnd': True,
        'IsCloseDialog': True,
        'EndDialogOption': 0,
        'IsAnimeDriven': False,
        'IsPlayASAllSlot': False,
        'ChoiceNumber': 0,
        'ChoiceLabel1': 0,
        'ChoiceLabel2': 0,
        'ChoiceLabel3': 0,
        'ChoiceLabel4': 0,
        'ChoiceDefaultNo': 0,
        'ChoiceCancelNo': 0,
        'IsNotBecomeSpeaker': False,
        'ChangeMstxtForActor': False,
        'IsAnonymous': False,
        'NotPlayLipSyncAnim': False,
        'IsNotOpenIfSkipedMostRecent': False,
        'MessageId': f'EventFlowMsg/GossipStone:{label}',
        'IsOverrideStyle': True,
        'OverrideStyle': 8,
        'ASName': 'TalkMonolog',
        'MaintainPerformanceState': 0,
    }


def _switch_multi(editor: FlowEditor, name: str, identifier: str, query: str, params: dict, case_map: dict[int, object]):
    from evfl.event import SwitchEvent
    from evfl.util import make_index, make_rindex

    owner = editor.actor(identifier)
    data = SwitchEvent()
    data.actor = make_rindex(owner)
    data.actor_query = make_rindex(editor._holder(owner.queries, query))
    data.cases = {k: make_index(target) for k, target in case_map.items() if target is not None}
    return editor._event(name, data, params)


def _condition_switch(editor: FlowEditor, name: str, kind: str, flag: str, on_true, on_false):
    if kind == 'boolexp':
        return editor.switch(
            name,
            'GameDataActor',
            'EventQueryIsGameDataBoolExp',
            {'GameDataName': flag},
            on_true,
            on_false,
        )
    return editor.switch(
        name,
        'GameDataActor',
        'EventQueryIsGameDataBool',
        {'GameDataName': flag, 'Index': -1},
        on_true,
        on_false,
    )


def patch_gossip_flow(raw_flow: bytes, steps: list[dict], options: dict) -> bytes:
    """Patch ``Event/EventFlow/GossipStone.bfevfl.zs`` with dynamic time-gated stall hints."""
    from evfl.util import make_index

    cfg = config_from_options(options)
    if cfg['max_stage'] <= 0:
        return raw_flow

    editor = FlowEditor(raw_flow, GOSSIP_FLOW)
    chart = editor.chart
    events_by_name = {e.name: e for e in chart.events}
    entries_by_name = {ep.name: ep for ep in chart.entry_points}
    if 'Talk' not in entries_by_name or 'Event6' not in events_by_name or 'Event90' not in events_by_name:
        raise ValueError('Unexpected GossipStone event flow.')
    if any(e.name.startswith('RandoHint_') for e in chart.events):
        raise ValueError('GossipStone stall hints already applied.')

    ev_init = events_by_name['Event6']
    ev_vanilla_rumor = events_by_name['Event90']

    # Terminal shared dialogues:
    talk_not_yet = editor.action('RandoHint_TalkNotYet', 'Npc_EventStarter', 'EventTalk', _talk_params('RandoHint_NotYet'))
    if cfg['mask'] == 'none':
        # If wearing Mask of Truth when not stalled yet, let the player hear the stone's vanilla rumor!
        not_stalled_entry = editor.switch(
            'RandoHint_CheckMaskVanillaFallback',
            'Player_Event',
            'EventQueryPlayerIsEquipArmor',
            {'ArmorName': 'Armor_Child_Mask_Truth', 'ArmorSlot': 0},
            ev_vanilla_rumor,
            talk_not_yet,
        )
    else:
        not_stalled_entry = talk_not_yet

    next_step_entry = editor.action('RandoHint_TalkAllClear', 'Npc_EventStarter', 'EventTalk', _talk_params('RandoHint_AllClear'))

    max_stage = cfg['max_stage']
    first_ticks = cfg['first_ticks']
    followup_ticks = cfg['followup_ticks']

    for step in reversed(steps):
        idx = step['step_index']
        l1, l2, l3 = step['labels']

        talk_s1 = editor.action(f'RandoHint_S{idx}_Talk1', 'Npc_EventStarter', 'EventTalk', _talk_params(l1))
        reset_for_s1 = editor.action(
            f'RandoHint_S{idx}_Reset1',
            'GameDataActor',
            'EventTriggerSetGameDataFloat',
            {'GameDataName': STALL_TICKS_FLOAT, 'Index': -1, 'Value': 0.0},
        )
        link(reset_for_s1, talk_s1)
        set_stage_1 = editor.action(
            f'RandoHint_S{idx}_SetStage1',
            'GameDataActor',
            'EventTriggerSetGameDataInt',
            {'GameDataName': STAGE_INT, 'Index': -1, 'Value': 1},
        )
        link(set_stage_1, reset_for_s1)
        set_active = editor.action(
            f'RandoHint_S{idx}_SetActive',
            'GameDataActor',
            'EventTriggerSetGameDataInt',
            {'GameDataName': ACTIVE_STEP_INT, 'Index': -1, 'Value': idx},
        )
        link(set_active, set_stage_1)

        new_step_timer = _switch_multi(
            editor,
            f'RandoHint_S{idx}_CheckFirstTimer',
            'GameDataActor',
            'EventQueryIsGameDataFloat',
            {'GameDataName': STALL_TICKS_FLOAT, 'Index': -1, 'Value': first_ticks},
            {0: not_stalled_entry, 1: set_active, 2: set_active},
        )

        if max_stage == 1:
            same_step_entry = talk_s1
        else:
            talk_s2 = editor.action(f'RandoHint_S{idx}_Talk2', 'Npc_EventStarter', 'EventTalk', _talk_params(l2))
            reset_for_s2 = editor.action(
                f'RandoHint_S{idx}_Reset2',
                'GameDataActor',
                'EventTriggerSetGameDataFloat',
                {'GameDataName': STALL_TICKS_FLOAT, 'Index': -1, 'Value': 0.0},
            )
            link(reset_for_s2, talk_s2)
            set_stage_2 = editor.action(
                f'RandoHint_S{idx}_SetStage2',
                'GameDataActor',
                'EventTriggerSetGameDataInt',
                {'GameDataName': STAGE_INT, 'Index': -1, 'Value': 2},
            )
            link(set_stage_2, reset_for_s2)
            from_s1_timer = _switch_multi(
                editor,
                f'RandoHint_S{idx}_CheckFollow2',
                'GameDataActor',
                'EventQueryIsGameDataFloat',
                {'GameDataName': STALL_TICKS_FLOAT, 'Index': -1, 'Value': followup_ticks},
                {0: talk_s1, 1: set_stage_2, 2: set_stage_2},
            )

            if max_stage == 2:
                same_step_entry = _switch_multi(
                    editor,
                    f'RandoHint_S{idx}_CheckStage',
                    'GameDataActor',
                    'EventQueryIsGameDataInt',
                    {'GameDataName': STAGE_INT, 'Index': -1, 'Value': 2},
                    {0: from_s1_timer, 1: talk_s2, 2: talk_s2},
                )
            else:
                talk_s3 = editor.action(f'RandoHint_S{idx}_Talk3', 'Npc_EventStarter', 'EventTalk', _talk_params(l3))
                reset_for_s3 = editor.action(
                    f'RandoHint_S{idx}_Reset3',
                    'GameDataActor',
                    'EventTriggerSetGameDataFloat',
                    {'GameDataName': STALL_TICKS_FLOAT, 'Index': -1, 'Value': 0.0},
                )
                link(reset_for_s3, talk_s3)
                set_stage_3 = editor.action(
                    f'RandoHint_S{idx}_SetStage3',
                    'GameDataActor',
                    'EventTriggerSetGameDataInt',
                    {'GameDataName': STAGE_INT, 'Index': -1, 'Value': 3},
                )
                link(set_stage_3, reset_for_s3)
                from_s2_timer = _switch_multi(
                    editor,
                    f'RandoHint_S{idx}_CheckFollow3',
                    'GameDataActor',
                    'EventQueryIsGameDataFloat',
                    {'GameDataName': STALL_TICKS_FLOAT, 'Index': -1, 'Value': followup_ticks},
                    {0: talk_s2, 1: set_stage_3, 2: set_stage_3},
                )
                same_step_entry = _switch_multi(
                    editor,
                    f'RandoHint_S{idx}_CheckStage',
                    'GameDataActor',
                    'EventQueryIsGameDataInt',
                    {'GameDataName': STAGE_INT, 'Index': -1, 'Value': 2},
                    {0: from_s1_timer, 1: from_s2_timer, 2: talk_s3},
                )

        handle_step = _switch_multi(
            editor,
            f'RandoHint_S{idx}_CheckActive',
            'GameDataActor',
            'EventQueryIsGameDataInt',
            {'GameDataName': ACTIVE_STEP_INT, 'Index': -1, 'Value': idx},
            {0: new_step_timer, 1: same_step_entry, 2: new_step_timer},
        )

        # Gate on any OR-groups (e.g. Fairy Ocarina OR Ocarina of Time, Magic OR Double Magic)
        gated_target = handle_step
        for group_idx, group in enumerate(reversed(step.get('prereq_any', ()))):
            or_chain = next_step_entry
            for cand_idx, (ckind, cflag) in enumerate(reversed(group)):
                or_chain = _condition_switch(
                    editor,
                    f'RandoHint_S{idx}_Any{group_idx}_{cand_idx}',
                    ckind,
                    cflag,
                    gated_target,
                    or_chain,
                )
            gated_target = or_chain

        # Gate on all required prerequisite flags
        for pre_idx, (pkind, pflag) in enumerate(reversed(step.get('prereqs', ()))):
            gated_target = _condition_switch(
                editor,
                f'RandoHint_S{idx}_Pre{pre_idx}',
                pkind,
                pflag,
                gated_target,
                next_step_entry,
            )

        # Skip this step if Link already holds the capability tier or required token count
        skip_target = next_step_entry
        if step.get('min_tokens', 0) > 0:
            gated_target = _switch_multi(
                editor,
                f'RandoHint_S{idx}_TokCnt',
                'GameDataActor',
                'EventQueryIsGameDataInt',
                {'GameDataName': 'PouchData.Item_Token_Gold.StockNum', 'Index': -1, 'Value': int(step['min_tokens'])},
                {0: gated_target, 1: skip_target, 2: skip_target},
            )
        for sat_idx, sat_flag in enumerate(reversed(step.get('satisfied_flags', ()))):
            gated_target = _condition_switch(
                editor,
                f'RandoHint_S{idx}_Sat{sat_idx}',
                'bool',
                sat_flag,
                skip_target,
                gated_target,
            )

        # Skip this step if its completion condition is already True
        next_step_entry = _condition_switch(
            editor,
            f'RandoHint_S{idx}_Done',
            step['done_kind'],
            step['done_flag'],
            skip_target,
            gated_target,
        )

    ev_init.data.nxt = make_index(next_step_entry)
    if cfg['mask'] == 'none':
        entries_by_name['Talk'].main_event = make_index(ev_init)

    result, _ = editor.write('GossipStone stall hints')
    return result


def patch_main_update_stall_timer(raw_ainb: bytes, steps: list[dict]) -> bytes:
    """Add active-gameplay stall counter and one-shot progression reset watchers to MainUpdate."""
    import ainb

    document = ainb.AINB.from_binary(raw_ainb).as_dict()
    nodes = document['Nodes']
    root = nodes[0]
    if root['Node Type'] != 'Element_Simultaneous' or 'Is Root Node' not in root['Flags']:
        raise ValueError('Unexpected MainUpdate root.')
    if any(
        p.get('Default Value') == STALL_TICKS_FLOAT
        for n in nodes
        for p in n.get('Parameters', {}).get('Inputs', {}).get('String', ())
    ):
        raise ValueError('MainUpdate already contains RandoHint.StallTicks.')

    dummy = next(n for n in nodes if n['Name'] == 'SeqExecuteGenericDummyAction')
    bool_selector_model = next(n for n in nodes if n['Node Type'] == 'Element_BoolSelector')
    once_prop = {'Bool': [{'Name': 'ExecuteEveryFrame', 'Default Value': False, 'Flags': []}]}
    query_prop = {'Bool': [{'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []}]}

    def guid(index: int) -> str:
        return f'0a9a9d00-0000-4000-8000-{index:012x}'

    def user(index: int, name: str, inputs: dict, outputs: dict | None = None, flags=(), properties=None, queries=None, plugs=None):
        return {
            'Node Type': 'UserDefined',
            'Node Index': index,
            'Name': name,
            'GUID': guid(index),
            'Flags': list(flags),
            'Queries': list(queries or ()),
            'Attachments': [],
            'Properties': properties or {},
            'Parameters': {'Inputs': inputs, 'Outputs': outputs or {}},
            'XLink Actions': [],
            'Plugs': plugs or {},
        }

    # 1. Active-gameplay stall counter (ticks at 30.0 units/sec via SeqQueryGetGameFrameStepRate)
    rate_i, cur_i, f32_sel_i, add_i, cap_idle_i = range(len(nodes), len(nodes) + 5)
    rate_node = user(
        rate_i,
        'SeqQueryGetGameFrameStepRate',
        {},
        {'Float': [{'Name': 'GameFrameStepRate', 'Is Output': True}]},
        flags=['Is Query'],
        properties=copy.deepcopy(query_prop),
    )
    cur_node = user(
        cur_i,
        'SeqQueryGetNonStructGameDataFloat',
        {
            'Int': [ainb_input('GameDataIndex', -1, True)],
            'Bool': [ainb_input('IsDirect', False, True)],
            'String': [ainb_input('GameDataFullName', STALL_TICKS_FLOAT)],
        },
        {'Float': [{'Name': 'Value', 'Is Output': True}]},
        flags=['Is Query'],
        properties=copy.deepcopy(query_prop),
    )
    f32_selector = {
        'Node Type': 'Element_F32Selector',
        'Node Index': f32_sel_i,
        'Name': '',
        'GUID': guid(f32_sel_i),
        'Flags': [],
        'Queries': [cur_i],
        'Attachments': [],
        'Properties': {
            'Int': [
                {'Name': 'CalculateTiming', 'Default Value': 0, 'Flags': []},
                {'Name': 'PlugJudgeType', 'Default Value': 0, 'Flags': []},
            ],
            'Bool': [
                {'Name': 'ChildFrameSync', 'Default Value': False, 'Flags': []},
                {'Name': 'IsNoSelectWhenChildBusy', 'Default Value': False, 'Flags': []},
            ],
            'Float': [
                {'Name': 'InputValue', 'Default Value': 0.0, 'Flags': []},
            ],
        },
        'Parameters': {
            'Inputs': {
                'Float': [
                    {
                        'Name': 'Input',
                        'Default Value': 0.0,
                        'Node Index': cur_i,
                        'Output Index': 0,
                        'Flags': [],
                    }
                ]
            },
            'Outputs': {},
        },
        'XLink Actions': [],
        'Plugs': {
            'Generic': [
                {'Node Index': cur_i, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0.0}
            ],
            'Child': [
                {
                    'Node Index': add_i,
                    'Name': '',
                    'Condition Min': 0.0,
                    'Condition Max': MAX_STALL_TICKS,
                },
                {
                    'Node Index': cap_idle_i,
                    'Name': '',
                    'Is Default': True,
                },
            ],
        },
    }
    add_node = user(
        add_i,
        'SeqExecuteAddNonStructGameDataFloat',
        {
            'Int': [ainb_input('GameDataIndex', -1, True)],
            'Float': [
                {
                    'Name': 'Value',
                    'Default Value': 0.0,
                    'Node Index': rate_i,
                    'Output Index': 0,
                    'Flags': [],
                }
            ],
            'String': [ainb_input('GameDataFullName', STALL_TICKS_FLOAT)],
        },
        queries=[rate_i],
        plugs={'Generic': [{'Node Index': rate_i, 'Name': 'Value'}]},
    )
    cap_idle = copy.deepcopy(dummy)
    cap_idle.update({'Node Index': cap_idle_i, 'GUID': guid(cap_idle_i)})
    nodes.extend([rate_node, cur_node, f32_selector, add_node, cap_idle])
    root['Plugs']['Child'].append({'Node Index': f32_sel_i, 'Name': ''})

    # 2. One-shot progression latch watchers (reset StallTicks = 0.0 when any step completes)
    groups = []
    for pos, step in enumerate(steps):
        if pos % WATCHER_GROUP == 0:
            grp = copy.deepcopy(root)
            grp.update({'Node Index': len(nodes), 'GUID': guid(len(nodes)), 'Flags': [], 'Plugs': {'Child': []}})
            nodes.append(grp)
            root['Plugs']['Child'].append({'Node Index': grp['Node Index'], 'Name': ''})
            groups.append(grp)

        q_done_i, sel_done_i, q_seen_i, sel_seen_i, both_i, set_seen_i, clr_ticks_i, idle_a_i, idle_b_i = range(
            len(nodes), len(nodes) + 9
        )
        if step['done_kind'] == 'boolexp':
            q_done = user(
                q_done_i,
                'SeqQueryGetNonStructGameDataBoolExp',
                {
                    'Int': [ainb_input('GameDataIndex', -1, True)],
                    'Bool': [ainb_input('IsDirect', False, True)],
                    'String': [ainb_input('GameDataFullName', step['done_flag'])],
                },
                {'Bool': [{'Name': 'Value', 'Is Output': True}]},
                flags=['Is Query'],
                properties=copy.deepcopy(query_prop),
            )
        else:
            q_done = user(
                q_done_i,
                'SeqQueryGetNonStructGameDataBool',
                {
                    'Int': [ainb_input('GameDataIndex', -1, True)],
                    'Bool': [ainb_input('IsDirect', True)],
                    'String': [ainb_input('GameDataFullName', step['done_flag'])],
                },
                {'Bool': [{'Name': 'Value', 'Is Output': True}]},
                flags=['Is Query'],
                properties=copy.deepcopy(query_prop),
            )

        sel_done = copy.deepcopy(bool_selector_model)
        sel_done.update({
            'Node Index': sel_done_i,
            'GUID': guid(sel_done_i),
            'Queries': [q_done_i],
            'Flags': [f for f in sel_done['Flags'] if f != 'Is Root Node'],
            'Parameters': {
                'Inputs': {'Bool': [{'Name': 'Input', 'Default Value': False, 'Node Index': q_done_i, 'Output Index': 0, 'Flags': []}]},
                'Outputs': {},
            },
            'Plugs': {
                'Generic': [{'Node Index': q_done_i, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
                'Child': [{'Node Index': sel_seen_i, 'Name': 'True'}, {'Node Index': idle_a_i, 'Name': 'False'}],
            },
        })

        q_seen = user(
            q_seen_i,
            'SeqQueryGetNonStructGameDataBool',
            {
                'Int': [ainb_input('GameDataIndex', -1, True)],
                'Bool': [ainb_input('IsDirect', True)],
                'String': [ainb_input('GameDataFullName', step['seen_flag'])],
            },
            {'Bool': [{'Name': 'Value', 'Is Output': True}]},
            flags=['Is Query'],
            properties=copy.deepcopy(query_prop),
        )

        sel_seen = copy.deepcopy(bool_selector_model)
        sel_seen.update({
            'Node Index': sel_seen_i,
            'GUID': guid(sel_seen_i),
            'Queries': [q_seen_i],
            'Flags': [f for f in sel_seen['Flags'] if f != 'Is Root Node'],
            'Parameters': {
                'Inputs': {'Bool': [{'Name': 'Input', 'Default Value': False, 'Node Index': q_seen_i, 'Output Index': 0, 'Flags': []}]},
                'Outputs': {},
            },
            'Plugs': {
                'Generic': [{'Node Index': q_seen_i, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
                'Child': [{'Node Index': idle_b_i, 'Name': 'True'}, {'Node Index': both_i, 'Name': 'False'}],
            },
        })

        both = copy.deepcopy(root)
        both.update({
            'Node Index': both_i,
            'GUID': guid(both_i),
            'Flags': [],
            'Plugs': {'Child': [{'Node Index': set_seen_i, 'Name': ''}, {'Node Index': clr_ticks_i, 'Name': ''}]},
        })
        set_seen = user(
            set_seen_i,
            'SeqOneShotSetNonStructGameDataBool',
            {
                'Int': [ainb_input('GameDataIndex', -1, True)],
                'Bool': [ainb_input('Value', True)],
                'String': [ainb_input('GameDataFullName', step['seen_flag'])],
            },
            properties=copy.deepcopy(once_prop),
        )
        clr_ticks = user(
            clr_ticks_i,
            'SeqOneShotSetNonStructGameDataFloat',
            {
                'Int': [ainb_input('GameDataIndex', -1, True)],
                'Float': [ainb_input('Value', 0.0, True)],
                'String': [ainb_input('GameDataFullName', STALL_TICKS_FLOAT)],
            },
            properties=copy.deepcopy(once_prop),
        )
        idle_a = copy.deepcopy(dummy)
        idle_a.update({'Node Index': idle_a_i, 'GUID': guid(idle_a_i)})
        idle_b = copy.deepcopy(dummy)
        idle_b.update({'Node Index': idle_b_i, 'GUID': guid(idle_b_i)})

        nodes.extend([q_done, sel_done, q_seen, sel_seen, both, set_seen, clr_ticks, idle_a, idle_b])
        groups[-1]['Plugs']['Child'].append({'Node Index': sel_done_i, 'Name': ''})

    return ainb_to_binary(document)
