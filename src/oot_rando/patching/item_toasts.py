"""Unified non-blocking HUD toast patches across all offline item acquisitions.

Orchestrates the 8 item-get, chest, shop, pouch, and action-guide EventFlow
patches from ``toast_pouch_guide``, ``toast_chests``, and ``toast_pickups`` so
both randomizer seeds (``randomizer_core.py``) and standalone quality-of-life
installs (``qol_install.py``) apply identical non-blocking HUD toasts and
``verify.py`` replays them deterministically.
"""
from __future__ import annotations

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
SIMPLE_INFO_TOAST_LABELS = (
    'CannotUseAmiiboToday',
    'CannotUseUnsupportedAmiibo',
    'CannotUseAmiiboHere',
)
# Group=2, Type=3 MSBT control tag reading UI_MessageTargetActorName -> <Actor>_Name in PouchContent.msbt
TARGET_ACTOR_NAME_TAG = b'\x0e\x02\x00\x03\x00\x1d\x00\x19\x00UI_MessageTargetActorName\xff\xff'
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


def toast_message_bytes(lang: str) -> bytes:
    """NUL-terminated MSBT message bytes for ``SimpleInfo_00`` dynamic item-get banner."""
    prefix, suffix = _TOAST_TEMPLATES.get(lang, _TOAST_TEMPLATES['USen'])
    return prefix.encode('utf-8') + TARGET_ACTOR_NAME_TAG + suffix.encode('utf-8') + b'\0'


def patch_simple_info_mals(raw_archive: bytes, lang: str) -> bytes:
    """Update unused Amiibo ``SimpleInfo_00`` entries in one ``Mals/*.Product.110.sarc`` archive."""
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
    return byml_codec.build_sarc(files)


def apply_toast_mals(extra_raw: dict, members, current_raw) -> list[str]:
    """Patch ``SimpleInfo_00.msbt`` across all ``Mals/*.Product.110.sarc.zs`` archives."""
    mals_paths = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)
    for mpath in mals_paths:
        lang = mpath.split('/', 1)[1].split('.', 1)[0]
        extra_raw[mpath] = patch_simple_info_mals(current_raw(mpath), lang)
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
