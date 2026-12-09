import os
import unittest

import _src_path  # noqa: F401

from oot_rando.catalog.hashing import murmur3
from oot_rando.formats import byml_codec, msbt
from oot_rando.formats.evfl_tools import parse_flow
from oot_rando.formats.inspect_nup import Nup
from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
from oot_rando.game.tracking_metadata import GAMEDATA
from oot_rando.game.world_maps import effective_members
from oot_rando.logic import rando_options
from oot_rando.patching import gossip_hints
from oot_rando.randomizer import settings_string
from oot_rando.randomizer.randomizer_core import Settings, settings_identity

NUP_PATH = os.environ.get(
    "OOT_NUP",
    "/run/media/araragi/Storage 2/goodzeldanup/The Legend of Zelda Ocarina of Time [0400486024DEC000][v131072].nup",
)


class GossipHintsTests(unittest.TestCase):
    def test_default_off_preserves_seed_identity_and_settings_string(self):
        base_opts = rando_options.preset("ap_defaults")
        s1 = Settings(seed="hint-identity-seed", randomize_chests=False, open_forest=True, full=base_opts)
        d1 = s1.to_dict()
        self.assertNotIn("gossip_stall_hints", d1["full"])
        self.assertNotIn("gossip_stall_minutes", d1["full"])
        self.assertNotIn("gossip_stall_followup", d1["full"])
        self.assertNotIn("gossip_stall_mask", d1["full"])

        s2 = Settings(
            seed="hint-identity-seed",
            randomize_chests=False,
            open_forest=True,
            full=dict(
                base_opts,
                gossip_stall_hints="three_stage",
                gossip_stall_minutes=40,
                gossip_stall_followup="full",
                gossip_stall_mask="mask_of_truth",
            ),
        )
        self.assertNotEqual(settings_identity(s1), settings_identity(s2))
        roundtripped, _ = settings_string.decode(settings_string.encode(s2))
        self.assertEqual(roundtripped.full["gossip_stall_hints"], "three_stage")
        self.assertEqual(roundtripped.full["gossip_stall_minutes"], 40)
        self.assertEqual(roundtripped.full["gossip_stall_followup"], "full")
        self.assertEqual(roundtripped.full["gossip_stall_mask"], "mask_of_truth")

    def test_option_validation_bounds_and_modes(self):
        for mode in ("off", "one_stage", "two_stage", "three_stage"):
            v = rando_options.validate({"gossip_stall_hints": mode}, supported_only=True)
            self.assertEqual(v["gossip_stall_hints"], mode)
        for bad_min in (19, 61):
            with self.assertRaises(ValueError):
                rando_options.validate({"gossip_stall_minutes": bad_min}, supported_only=True)
        v_ok = rando_options.validate(
            {
                "gossip_stall_hints": "two_stage",
                "gossip_stall_minutes": 20,
                "gossip_stall_followup": "half",
                "gossip_stall_mask": "none",
            },
            supported_only=True,
        )
        self.assertEqual(v_ok["gossip_stall_minutes"], 20)

    def test_plan_hint_steps_filters_filler_and_orders_spheres_and_story(self):
        spoiler_rows = [
            {
                "id": "KokiriForest#1",
                "location": "KF Kokiri Sword Chest",
                "item": "Kokiri Sword",
                "ap_item": "Kokiri Sword",
                "actor": "Item_Sword_Kokiri",
                "source": "chest",
                "sphere": 0,
            },
            {
                "id": "DekuTree#2",
                "location": "Deku Tree Compass Chest",
                "item": "Piece of Heart",
                "ap_item": "Piece of Heart",
                "actor": "Obj_Heart_Piece",
                "source": "chest",
                "sphere": 1,
            },
            {
                "id": "ForestTemple#3",
                "location": "Forest Temple Bow Chest",
                "item": "Bow",
                "ap_item": "Bow",
                "actor": "Item_Prog_Bow_1",
                "source": "chest",
                "sphere": 2,
            },
            {
                "id": "WaterTemple#4",
                "location": "Water Temple Longshot Chest",
                "item": "Bow",
                "ap_item": "Bow",
                "actor": "Item_Prog_Bow_2",
                "source": "chest",
                "sphere": 3,
            },
        ]
        checks_rows = [
            {"id": "KokiriForest#1", "region": "Kokiri Forest"},
            {"id": "DekuTree#2", "region": "Deku Tree"},
            {"id": "ForestTemple#3", "region": "Forest Temple"},
            {"id": "WaterTemple#4", "region": "Water Temple"},
        ]
        playthrough_rows = [
            {"sphere": 0, "items": ["KF Kokiri Sword Chest : Kokiri Sword"]},
            {"sphere": 1, "items": ["Deku Tree Compass Chest : Piece of Heart"]},
            {"sphere": 2, "items": ["Forest Temple Bow Chest : Bow"]},
            {"sphere": 3, "items": ["Water Temple Longshot Chest : Bow"]},
        ]
        opts = rando_options.validate(
            {
                "gossip_stall_hints": "three_stage",
                "trials": 2,
            }
        )
        steps = gossip_hints.plan_hint_steps(
            spoiler_rows,
            checks_rows,
            playthrough_rows,
            {"KokiriForest#1": "RandoCheck.test.1", "ForestTemple#3": "RandoCheck.test.3", "WaterTemple#4": "RandoCheck.test.4"},
            {"ForestTemple#3": "Item_Prog_Bow_1", "WaterTemple#4": "Item_Prog_Bow_2"},
            ["Forest", "Spirit"],
            opts,
            open_forest=True,
        )
        item_steps = [s for s in steps if s["kind"] == "item"]
        # Piece of Heart and 2nd Quiver (Bow copy #2) are excluded; Kokiri Sword and 1st Bow remain in sphere order!
        self.assertEqual([s["id"] for s in item_steps], ["KokiriForest#1", "ForestTemple#3"])
        self.assertIn("IsGet.Weapon_Range_Bow", item_steps[1]["satisfied_flags"])
        story_keys = [s["key"] for s in steps if s["kind"] == "story"]
        self.assertIn("story_child_zelda", story_keys)
        self.assertIn("story_kakariko_gate", story_keys)
        self.assertIn("story_king_zora", story_keys)
        self.assertIn("story_zelda_escape", story_keys)
        self.assertIn("story_door_of_time", story_keys)
        self.assertIn("story_trial_forest", story_keys)
        self.assertIn("story_trial_spirit", story_keys)

    @unittest.skipUnless(os.path.isfile(NUP_PATH), "Requires OOT_NUP")
    def test_nup_binary_patches_for_all_three_modes_and_mask_settings(self):
        import ainb

        nup = Nup(NUP_PATH)
        try:
            d = dictionaries(nup)
            members = effective_members(nup)
            raw_gd = decompress(nup.read(members[GAMEDATA]), d)
            raw_flow = decompress(nup.read(members[gossip_hints.GOSSIP_FLOW_PATH]), d)
            raw_mu = nup.read(members[gossip_hints.MAIN_UPDATE])
            raw_mals = decompress(nup.read(members["Mals/USen.Product.110.sarc.zs"]), d)

            opts = rando_options.validate(
                {
                    "gossip_stall_hints": "three_stage",
                    "gossip_stall_minutes": 30,
                    "gossip_stall_followup": "half",
                    "gossip_stall_mask": "none",
                    "trials": 1,
                }
            )
            steps = gossip_hints.plan_hint_steps(
                [
                    {
                        "id": "KokiriForest#1",
                        "location": "KF Kokiri Sword Chest",
                        "item": "Kokiri Sword",
                        "ap_item": "Kokiri Sword",
                        "actor": "Item_Sword_Kokiri",
                        "source": "chest",
                        "sphere": 0,
                    }
                ],
                [{"id": "KokiriForest#1", "region": "Kokiri Forest"}],
                [{"sphere": 0, "items": ["KF Kokiri Sword Chest : Kokiri Sword"]}],
                {"KokiriForest#1": "RandoCheck.seed.KokiriForest#1"},
                {},
                ["Light"],
                opts,
                open_forest=True,
            )

            patched_gd = gossip_hints.register_gamedata(raw_gd, steps)
            gd_data = byml_codec.load(patched_gd)["root"]["Data"]
            self.assertIn(murmur3(gossip_hints.STALL_TICKS_FLOAT), {int(e["Hash"]) for e in gd_data["Float"]})
            self.assertIn(murmur3(gossip_hints.ACTIVE_STEP_INT), {int(e["Hash"]) for e in gd_data["Int"]})
            self.assertIn(murmur3(gossip_hints.STAGE_INT), {int(e["Hash"]) for e in gd_data["Int"]})

            for mode in ("one_stage", "two_stage", "three_stage"):
                for mask_mode in ("none", "mask_of_truth"):
                    cur_opts = dict(opts, gossip_stall_hints=mode, gossip_stall_mask=mask_mode)
                    patched_flow = gossip_hints.patch_gossip_flow(raw_flow, steps, cur_opts)
                    parsed = parse_flow(patched_flow)
                    ep_talk = next(ep for ep in parsed.flowchart.entry_points if ep.name == "Talk")
                    if mask_mode == "none":
                        self.assertEqual(ep_talk.main_event.v.name, "Event6")
                    else:
                        self.assertEqual(ep_talk.main_event.v.name, "Event112")

                    cfg = gossip_hints.config_from_options(cur_opts)
                    patched_mals = gossip_hints.patch_mals_archive(raw_mals, "USen", steps, cfg)
                    msg = msbt.load(sarc(patched_mals)[gossip_hints.GOSSIP_MSG_FILE])
                    self.assertIsNotNone(msg.get("RandoHint_NotYet"))
                    self.assertIsNotNone(msg.get("RandoHint_AllClear"))
                    self.assertIsNotNone(msg.get("RandoHint_S1_1"))
                    if mode == "one_stage":
                        self.assertIsNone(msg.get("RandoHint_S1_2"))
                    elif mode == "two_stage":
                        self.assertIsNotNone(msg.get("RandoHint_S1_2"))
                        self.assertIsNone(msg.get("RandoHint_S1_3"))
                    else:
                        self.assertIsNotNone(msg.get("RandoHint_S1_3"))

            patched_mu = gossip_hints.patch_main_update_stall_timer(raw_mu, steps)
            mu_doc = ainb.AINB.from_binary(patched_mu).as_dict()
            node_names = [n["Name"] or n["Node Type"] for n in mu_doc["Nodes"]]
            self.assertIn("SeqQueryGetGameFrameStepRate", node_names)
            self.assertIn("Element_F32Selector", node_names)
            self.assertIn("SeqExecuteAddNonStructGameDataFloat", node_names)
        finally:
            nup.stream.close()


if __name__ == "__main__":
    unittest.main()
