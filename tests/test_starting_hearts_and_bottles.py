import _src_path  # noqa: F401  (src on sys.path)
import unittest
"""Tests for starting Heart Containers, Pieces of Heart, and Bottles across opening patch & tracker."""

from oot_rando.randomizer.randomizer_core import (
    STARTING_ITEMS,
    starting_heart_values,
    starting_pouch_items,
)
from oot_rando.tracker.auto_tracker import (
    HEART_PIECE_INT_HASH,
    MAX_LIFE_INT_HASH,
    count_starting_bottles,
    count_starting_hearts,
    resolve_snapshot_inventory,
)


def test_starting_heart_values_and_pouch_items_filtering():
    full = {
        "starting": [
            {"item": "Heart Container", "actor": "Obj_Heart_Container"},
            {"item": "Heart Container", "actor": "Obj_Heart_Container"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Kokiri Sword", "actor": "Weapon_Sword_Kokiri"},
        ],
        "options": {},
    }
    # 2 Heart Containers + 6 Pieces of Heart = 3 full extra hearts (+12 quarter-hearts -> 24)
    # and 2 remainder Obj_Heart_Piece actors in the pouch.
    assert starting_heart_values(full) == {
        "PlayerStatus.Life": 24,
        "PlayerStatus.MaxLife": 24,
    }
    pouch = starting_pouch_items(full)
    assert "Obj_Heart_Container" not in pouch
    assert pouch.count("Obj_Heart_Piece") == 2
    assert "Weapon_Sword_Kokiri" in pouch
    assert pouch[: len(STARTING_ITEMS)] == list(STARTING_ITEMS)


def test_starting_heart_values_clamps_at_twenty_hearts_and_skips_under_four_pieces():
    # 3 Pieces of Heart alone -> 0 full extra hearts, 3 pouch pieces, no MaxLife override
    under_four = {
        "starting": [{"item": "Piece of Heart", "actor": "Obj_Heart_Piece"}] * 3,
        "options": {},
    }
    assert starting_heart_values(under_four) == {}
    assert starting_pouch_items(under_four).count("Obj_Heart_Piece") == 3

    # 19 Heart Containers -> clamped to 80 quarter-hearts (20 hearts max)
    capped = {
        "starting": [{"item": "Heart Container", "actor": "Obj_Heart_Container"}] * 19,
        "options": {},
    }
    assert starting_heart_values(capped) == {
        "PlayerStatus.Life": 80,
        "PlayerStatus.MaxLife": 80,
    }


def test_tracker_credits_solo_and_archipelago_starting_hearts_and_bottles():
    solo_manifest = {
        "starting": [
            {"item": "Heart Container", "actor": "Obj_Heart_Container"},
            {"item": "Heart Container", "actor": "Obj_Heart_Container"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Bottle", "actor": "Item_Bottle_Empty"},
        ]
    }
    ap_manifest = {"archipelago": {"starting": list(solo_manifest["starting"])}}

    assert count_starting_hearts(solo_manifest) == (2, 3)
    assert count_starting_hearts(ap_manifest) == (2, 3)
    assert count_starting_bottles(solo_manifest) == 1
    assert count_starting_bottles(ap_manifest) == 1

    # Simulate collecting 1 additional Piece of Heart check in-game (3 starting + 1 check = 4 pieces -> +1 heart)
    metadata = {
        "inventory": [],
        "checks": {
            "chk_hp_1": {
                "item": "Piece of Heart",
                "collection": {"type": "bool", "hash": 12345},
            }
        },
    }
    snapshot = {"bool": {12345: True}, "int": {}, "enum": {}, "strings": {}}

    for mf in (solo_manifest, ap_manifest):
        counts, _known, done = resolve_snapshot_inventory(snapshot, metadata, mf)
        assert done == 1
        assert counts["Heart Container"] == 2
        assert counts["Piece of Heart"] == 4
        assert counts["Hearts"] == 6  # 3 base + 2 HC + (4 PoH // 4)
        assert counts["Heart Pieces"] == 0
        assert counts["Bottle"] == 1


def test_tracker_reconciles_live_ram_max_life_and_heart_pieces():
    manifest = {
        "starting": [
            {"item": "Heart Container", "actor": "Obj_Heart_Container"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
            {"item": "Piece of Heart", "actor": "Obj_Heart_Piece"},
        ]
    }
    snapshot = {
        "bool": {},
        "int": {MAX_LIFE_INT_HASH: 16, HEART_PIECE_INT_HASH: 2},
        "enum": {},
        "strings": {},
    }
    counts, known, _done = resolve_snapshot_inventory(snapshot, {"inventory": [], "checks": {}}, manifest)
    assert counts["Hearts"] == 4
    assert counts["Heart Pieces"] == 2
    assert "Heart Pieces" in known


class StartingHeartsAndBottlesTests(unittest.TestCase):
    pass


for _name, _fn in list(globals().items()):
    if _name.startswith("test_") and callable(_fn):
        setattr(StartingHeartsAndBottlesTests, _name, lambda self, _f=_fn: _f())
        del globals()[_name]


if __name__ == "__main__":
    unittest.main()
