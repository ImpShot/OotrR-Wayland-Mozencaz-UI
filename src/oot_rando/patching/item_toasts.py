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
    patch_action_guide_toasts,
    patch_get_pouch_content,
)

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
