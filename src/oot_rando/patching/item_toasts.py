"""Unified non-blocking HUD toast patches across all offline item acquisitions.

Orchestrates the 8 item-get, chest, shop, pouch, and action-guide EventFlow
patches from ``toast_pouch_guide``, ``toast_chests``, and ``toast_pickups`` so
both randomizer seeds (``randomizer_core.py``) and standalone quality-of-life
installs (``qol_install.py``) apply identical non-blocking HUD toasts and
``verify.py`` replays them deterministically.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from oot_rando.patching.toast_chests import (
    BIG_CHEST_FLOW,
    SMALL_CHEST_FLOW,
    patch_big_chest_toasts,
    patch_small_chest_toasts,
)
from oot_rando.patching.toast_pickups import (
    DM_SY_GET_FLOW,
    DM_SY_GET_IN_EVENT_FLOW,
    DM_SY_GET_WITHOUT_PLAYER_FLOW,
    DM_SY_SHOP_GET_FLOW,
    SHOP_TOAST_ACTORS,
    patch_dm_sy_get,
    patch_dm_sy_get_in_event,
    patch_dm_sy_get_without_player,
    patch_dm_sy_shop_get,
)
from oot_rando.patching.toast_pouch_guide import (
    ACTION_GUIDE_FLOW,
    GET_POUCH_CONTENT_FLOW,
    SIMPLE_INFO_TOAST_TYPE,
    patch_action_guide_toasts,
    patch_get_pouch_content,
)

SIMPLE_INFO_MSBT = 'LayoutMsg/SimpleInfo_00.msbt'
POUCH_CONTENT_MSBT = 'ActorMsg/PouchContent.msbt'
SIMPLE_INFO_TOAST_LABELS = (
    'CannotUseAmiiboToday',
    'CannotUseUnsupportedAmiibo',
    'CannotUseAmiiboHere',
)
# Group=2, Type=3 MSBT control tag reading UI_MessageTargetActorName -> <Actor>_Name in PouchContent.msbt
TARGET_ACTOR_NAME_TAG = b'\x0e\x02\x00\x03\x00\x1d\x00\x19\x00UI_MessageTargetActorName\xff\xff'

# Pre-set New-Game HavePlayedGetEvent flags for Recovery Hearts and Small/Large Magic Jars
# so C++ never diverts their first pickup into a blocking Dm_SY_Get pose/camera sequence.
FIRST_PICKUP_SUPPRESSED_FLAGS = {
    'HavePlayedGetEvent.Obj_Heart': True,
    'HavePlayedGetEvent.Obj_MagicJar_Small': True,
    'HavePlayedGetEvent.Obj_MagicJar_Large': True,
    'HavePlayedGetEvent.Shop_Heart_Bundle': True,
}

BIG_CHEST_EVENT_ROW_ID = 'Dm_SY_Treasurebox'
BIG_CHEST_EVENT_COMPONENT_LIST = (
    'Work/Event/EventSetting/EventSettingComponentList/'
    'FellingInGameFlowchartEvent.engine__event__EventSettingComponentList.gyml'
)

TOAST_PLACEMENTS = (
    'top_right',
    'top_center',
    'top_left',
    'bottom_right',
    'bottom_center',
    'bottom_left',
)
TOAST_PLACEMENT_LABELS = (
    ('top_right', 'Top Right'),
    ('top_center', 'Top Center'),
    ('top_left', 'Top Left'),
    ('bottom_right', 'Bottom Right'),
    ('bottom_center', 'Bottom Center'),
    ('bottom_left', 'Bottom Left'),
)
TOAST_DURATIONS = (2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0)
TOAST_DURATION_LABELS = tuple((val, f'{int(val)}s') for val in TOAST_DURATIONS)
DEFAULT_TOAST_DURATION = 4.0

_TOAST_TEMPLATES = {
    'EUde': ('Du hast ', ' erhalten!'),
    'EUen': ('You got ', '!'),
    'EUes': ('¡Has conseguido: ', '!'),
    'EUfr': ('Vous avez obtenu : ', ' !'),
    'EUit': ('Hai ottenuto: ', '!'),
    'EUnl': ('Je hebt ', ' gekregen!'),
    'EUpl': ('Zdobyto: ', '!'),
    'EUru': ('Получено: ', '!'),
    'JPja': ('', 'を手に入れた！'),
    'KRko': ('', ' 획득!'),
    'CNzh': ('获得了', '！'),
    'TWzh': ('獲得了', '！'),
    'USen': ('You got ', '!'),
    'USes': ('¡Has conseguido: ', '!'),
    'USfr': ('Vous avez obtenu : ', ' !'),
    'USpt': ('Você obteve: ', '!'),
}


def normalize_toast_placement(value: object) -> str:
    raw = str(value or '').strip().lower().replace('-', '_').replace(' ', '_')
    return raw if raw in TOAST_PLACEMENTS else 'top_right'


def normalize_toast_duration(value: object) -> float:
    if value is None or isinstance(value, bool):
        return DEFAULT_TOAST_DURATION
    raw = value
    if isinstance(raw, str):
        raw = raw.strip().lower()
        if raw.endswith('s'):
            raw = raw[:-1].strip()
    try:
        parsed = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_TOAST_DURATION
    if parsed != parsed or parsed in (float('inf'), float('-inf')):
        return DEFAULT_TOAST_DURATION
    return min(TOAST_DURATIONS, key=lambda preset: (abs(preset - parsed), preset))


def toast_message_bytes(lang: str) -> bytes:
    """NUL-terminated MSBT message bytes for ``SimpleInfo_00`` dynamic item-get banner."""
    prefix, suffix = _TOAST_TEMPLATES.get(lang, _TOAST_TEMPLATES['USen'])
    return prefix.encode('utf-8') + TARGET_ACTOR_NAME_TAG + suffix.encode('utf-8') + b'\0'


def actor_aliases_from_actor_info(actor_info_raw: bytes, extra_aliases: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build ``{actor_id: canonical_or_pouch_actor}`` map from ``RSDB/ActorInfo`` plus ``extra_aliases``."""
    from oot_rando.formats import byml_codec
    from oot_rando.game.item_forms import canonical_of, is_derived

    aliases: dict[str, str] = {}
    for row in byml_codec.load(actor_info_raw)['root']:
        if not isinstance(row, dict):
            continue
        rid = str(row.get('__RowId') or '')
        if not rid:
            continue
        aname = str(row.get('ActorName') or '')
        if aname and aname != rid:
            aliases[rid] = aname
        elif is_derived(rid):
            canon = canonical_of(rid)
            if canon and canon != rid:
                aliases[rid] = canon
    if extra_aliases:
        for k, v in extra_aliases.items():
            ks, vs = str(k or ''), str(v or '')
            if ks and vs and ks != vs:
                aliases[ks] = vs
    return aliases


def apply_first_pickup_suppression(gamedata_raw: bytes) -> bytes:
    """Set New-Game ``HavePlayedGetEvent.*`` defaults for Hearts and Magic Jars to ``True``."""
    from oot_rando.patching import game_defaults

    return game_defaults.set_new_game_defaults(gamedata_raw, FIRST_PICKUP_SUPPRESSED_FLAGS)


def patch_big_chest_event_setting(settings_raw: bytes) -> bytes:
    """Switch ``Dm_SY_Treasurebox`` from ``AllHideEvent`` to ``FellingInGameFlowchartEvent`` so HUD stays visible."""
    from oot_rando.formats import byml_codec

    document = byml_codec.load(settings_raw)
    found = False
    for row in document['root']:
        if isinstance(row, dict) and row.get('__RowId') == BIG_CHEST_EVENT_ROW_ID:
            row['EventSettingComponentList'] = BIG_CHEST_EVENT_COMPONENT_LIST
            found = True
            break
    if not found:
        raise ValueError(f'Missing EventSetting row: {BIG_CHEST_EVENT_ROW_ID}')
    return byml_codec.dump(document)


def patch_simple_info_mals(
    raw_archive: bytes,
    lang: str,
    actor_aliases: Mapping[str, str] | None = None,
) -> bytes:
    """Update ``SimpleInfo_00.msbt`` toast banners and derived ``PouchContent.msbt`` names in one Mals archive."""
    from oot_rando.formats import byml_codec, msbt
    from oot_rando.formats.inspect_resources import sarc

    files = dict(sarc(raw_archive))
    if SIMPLE_INFO_MSBT not in files:
        raise ValueError(f'Missing {SIMPLE_INFO_MSBT} in Mals archive ({lang}).')
    message = msbt.load(files[SIMPLE_INFO_MSBT])
    payload = toast_message_bytes(lang)
    for label in SIMPLE_INFO_TOAST_LABELS:
        if label not in message.labels:
            raise ValueError(f'Missing {label} in {SIMPLE_INFO_MSBT} ({lang}).')
        message.set_raw(label, payload)
    files[SIMPLE_INFO_MSBT] = msbt.dump(message)
    if actor_aliases is not None and POUCH_CONTENT_MSBT in files:
        patched_pouch, added = msbt.ensure_pouch_shop_captions(
            files[POUCH_CONTENT_MSBT],
            actor_aliases=actor_aliases,
        )
        if added:
            files[POUCH_CONTENT_MSBT] = patched_pouch
    return byml_codec.build_sarc(files)


def apply_toast_mals(
    extra_raw: dict,
    members,
    current_raw,
    actor_aliases: Mapping[str, str] | None = None,
) -> list[str]:
    """Patch ``SimpleInfo_00.msbt`` (and derived ``PouchContent.msbt`` aliases) across all ``Mals/*.Product.110.sarc.zs`` archives."""
    mals_paths = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)
    for mpath in mals_paths:
        lang = mpath.split('/', 1)[1].split('.', 1)[0]
        extra_raw[mpath] = patch_simple_info_mals(current_raw(mpath), lang, actor_aliases=actor_aliases)
    return mals_paths

TOAST_FLOWS = (
    GET_POUCH_CONTENT_FLOW,
    ACTION_GUIDE_FLOW,
    BIG_CHEST_FLOW,
    SMALL_CHEST_FLOW,
    DM_SY_GET_FLOW,
    DM_SY_GET_WITHOUT_PLAYER_FLOW,
    DM_SY_GET_IN_EVENT_FLOW,
    DM_SY_SHOP_GET_FLOW,
)


def apply_item_toasts(extra_raw: dict, current_flow, extra_shop_actors=(), prepatched: dict | None = None) -> dict:
    """Apply all 8 non-blocking HUD toast EventFlow patches into ``extra_raw``.

    Order constraints enforced by callers:
    * ``ACTION_GUIDE_FLOW``: must run AFTER all randomizer ``ActionGuide`` hooks
      (``ocarina_guide_on_get``, ``add_key_hook``, ``add_trap_hook``,
      ``add_converter``, ``add_bow_gate``, ``zelda_escape_on_item_get``).
    * ``BIG_CHEST_FLOW`` / ``SMALL_CHEST_FLOW``: supersede ``quick_chest`` /
      ``quick_small_chest`` and must run BEFORE ``chest_flags.add_entries``.
    * ``DM_SY_GET_IN_EVENT_FLOW``: must run BEFORE ``hook_sites`` (when full
      randomizer is active, passed via ``prepatched``) and BEFORE
      ``ap_mailbox.add_entries`` / ``cow_adapter.add_entries``.
    * All 8 flows must run BEFORE ``complete_event_info``.
    """
    already = prepatched or {}
    report: dict = {}
    for key, path, fn in (
        ('get_pouch_content', GET_POUCH_CONTENT_FLOW, patch_get_pouch_content),
        ('action_guide', ACTION_GUIDE_FLOW, patch_action_guide_toasts),
        ('big_chest', BIG_CHEST_FLOW, patch_big_chest_toasts),
        ('small_chest', SMALL_CHEST_FLOW, patch_small_chest_toasts),
        ('dm_sy_get', DM_SY_GET_FLOW, patch_dm_sy_get),
        ('dm_sy_get_without_player', DM_SY_GET_WITHOUT_PLAYER_FLOW, patch_dm_sy_get_without_player),
        ('dm_sy_get_in_event', DM_SY_GET_IN_EVENT_FLOW, patch_dm_sy_get_in_event),
    ):
        if already.get(key) is not None and path in extra_raw:
            report[key] = already[key]
        else:
            extra_raw[path], report[key] = fn(current_flow(path))
    extra_raw[DM_SY_SHOP_GET_FLOW], report['dm_sy_shop_get'] = patch_dm_sy_shop_get(
        current_flow(DM_SY_SHOP_GET_FLOW), extra_actors=extra_shop_actors
    )
    return report


def seed_toasts_reconciled(manifest: Mapping[str, object], enabled: bool = True) -> bool:
    """Return True when ``manifest`` already matches ``enabled`` with Longshot 4.0.0 toast schema."""
    want = bool(enabled)
    skips = manifest.get('skips') if isinstance(manifest.get('skips'), Mapping) else {}
    toast_cfg = skips.get('item_toasts') if isinstance(skips, Mapping) else None

    if manifest.get('kind') == 'qol':
        if not want:
            return toast_cfg is None
        return (
            isinstance(toast_cfg, Mapping)
            and toast_cfg.get('suppressed_first_pickups') == FIRST_PICKUP_SUPPRESSED_FLAGS
            and toast_cfg.get('big_chest_event_setting') is True
            and (toast_cfg.get('dm_sy_get') or {}).get('version') == 3
        )

    settings_doc = manifest.get('settings') if isinstance(manifest.get('settings'), Mapping) else {}
    recorded_toasts = settings_doc.get('in_game_toasts', True) is not False
    if recorded_toasts != want or bool(toast_cfg) != want:
        return False
    if not want:
        ap_mb = skips.get('ap_mailbox') if isinstance(skips, Mapping) else None
        if isinstance(ap_mb, Mapping) and ap_mb.get('toasts', True) is not False:
            return False
        return True
    return (
        isinstance(toast_cfg, Mapping)
        and toast_cfg.get('suppressed_first_pickups') == FIRST_PICKUP_SUPPRESSED_FLAGS
        and toast_cfg.get('big_chest_event_setting') is True
        and (toast_cfg.get('dm_sy_get') or {}).get('version') == 3
    )
