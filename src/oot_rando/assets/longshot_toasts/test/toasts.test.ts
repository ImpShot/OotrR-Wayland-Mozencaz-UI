import type { FakeGame, Tests } from "longshot/testing";

function parseOotrEvents(game: FakeGame): Record<string, unknown>[] {
  const out: Record<string, unknown>[] = [];
  for (const entry of game.logs) {
    const idx = entry.text.indexOf("[OOTR_EVENT]");
    if (idx >= 0) {
      out.push(JSON.parse(entry.text.slice(idx + "[OOTR_EVENT]".length)) as Record<string, unknown>);
    }
  }
  return out;
}

export default {
  "runs strictly headless with zero duplicate HUD, Tracker Window, F6/T keybinds, or 3D radar": async (
    game,
    assert,
  ) => {
    game.enterMap("KokiriForest_Child").setPlayer({
      life: 12,
      maxLife: 12,
      rupees: 25,
      position: { x: 0, y: 0, z: 0 },
    });
    await game.frames(4);

    const events = parseOotrEvents(game);
    assert.equal(events[0]?.type, "ready");

    // Zero duplicate Companion HUD card, zero detachable Tracker Window, zero 3D world radar
    assert.equal(game.ui.text().includes("OoTR"), false);
    assert.equal(game.ui.window("OoTR Tracker"), null);
    assert.equal(game.ui.worlds().length, 0);

    // Pressing F6 or holding T does NOT open any window or pulse Turbo-A
    game.input.holdKey("F6");
    await game.frames(2);
    game.input.releaseKey("F6");
    await game.frames(4);
    assert.equal(game.ui.window("OoTR Tracker"), null);

    game.input.holdKey("T");
    await game.frames(20);
    game.input.releaseKey("T");
    await game.frames(2);
    assert.equal(game.input.presses.length, 0);
  },

  "suppresses pickup toasts on title screen and renders positioned item-icon HUD toasts in play": async (
    game,
    assert,
  ) => {
    // Title-screen guard: demo pickups must NOT fire toasts while mode === "title"
    game.setState({ mode: "title" });
    await game.frames(2);
    game.takeItem("Item_DekuSeed", 10, "pickedUp");
    game.takeItem("Weapon_Sword_Master", 1, "event");
    await game.frames(3);
    assert.equal(game.ui.text().includes("Deku Seeds"), false);
    assert.equal(game.ui.text().includes("Master Sword"), false);

    // Enter active play
    game.enterMap("Market_Child").setPlayer({
      life: 12,
      maxLife: 12,
      rupees: 0,
      position: { x: 0, y: 0, z: 0 },
    });
    game.setState({ mode: "play" });
    game.loadSlot(0);
    await game.frames(3);

    // Register seed_actors mapping for a Blue Rupee pot (Obj_RandoOnce_8440b7dfcb4fdede -> Obj_Rupee_Blue)
    game.setSetting(
      "ootr_bridge_inline",
      JSON.stringify({
        seq: 1,
        seed_actors: {
          Obj_RandoOnce_8440b7dfcb4fdede: { actor: "Obj_Rupee_Blue", label: "Rupees (5)" },
          Obj_RandoOnce_8cee8cc772f1b51e: { actor: "Obj_Rupee_Green", label: "Rupee (1)" },
        },
      }),
    );
    await game.frames(3);

    // Simulate C++ PouchMgr firing BOTH BundleActor (Obj_Rupee_Green x5) AND container Obj_RandoOnce_8440b7dfcb4fdede x1
    game.takeItem("Obj_Rupee_Green", 5, "pickedUp");
    game.takeItem("Obj_RandoOnce_8440b7dfcb4fdede", 1, "pickedUp");
    await game.frames(3);
    assert.equal(game.ui.text().includes("+5 Rupees"), true);
    assert.equal(game.ui.text().includes("+10 Rupees"), false);

    // Rapid follow-up 1-rupee pot coalesces smoothly into +6 Rupees
    game.takeItem("Obj_RandoOnce_8cee8cc772f1b51e", 1, "pickedUp");
    await game.frames(3);
    assert.equal(game.ui.text().includes("+6 Rupees"), true);

    // Elemental Arrows and Fairy Bow toast cleanly with icons
    game.takeItem("Item_Arrow_Fire", 1, "event");
    game.takeItem("Weapon_Range_Bow", 1, "event");
    await game.frames(3);
    assert.equal(game.ui.text().includes("Fire Arrow"), true);
    assert.equal(game.ui.text().includes("Fairy Bow"), true);

    // Verify item image/icon node is rendered inside the active toast root and placed dynamically on screen
    const getToastRoot = () =>
      game.ui.tree().find((r) => r.surface === "hud" && (r as { hideWithGame?: boolean }).hideWithGame === false);
    const rootTopRight = getToastRoot();
    assert.equal(Boolean(rootTopRight), true);
    if (rootTopRight) {
      const boxTR = game.ui.layout(rootTopRight.node.id);
      assert.equal(boxTR.x > 1000, true);
      assert.equal(boxTR.y < 250, true);
    }
    const iconNodes = game.ui.nodes("hud").filter((n) => n.kind === "Icon" || n.kind === "Image");
    assert.equal(iconNodes.length >= 2, true);

    // Direct setting changes update placement AND emit [OOTR_EVENT] toast_settings
    game.setSetting("toast_placement", 4);
    await game.frames(3);
    const rootBottomCenter = getToastRoot();
    assert.equal(Boolean(rootBottomCenter), true);
    if (rootBottomCenter) {
      const boxBC = game.ui.layout(rootBottomCenter.node.id);
      assert.equal(boxBC.y > 700, true);
      assert.equal(boxBC.x > 400 && boxBC.x < 1200, true);
    }
    const toastEvents = parseOotrEvents(game).filter((e) => e.type === "toast_settings");
    assert.equal(toastEvents.length >= 1, true);
    assert.equal(toastEvents[toastEvents.length - 1]?.toast_placement, 4);

    // Bridge-state payload updates toast_placement and toasts_enabled live without re-emitting toast_settings loop
    const beforeBridgeEvents = toastEvents.length;
    game.setSetting(
      "ootr_bridge_inline",
      JSON.stringify({ seq: 2, toasts_enabled: true, toast_placement: 2 }),
    );
    await game.frames(3);
    const rootTopLeft = getToastRoot();
    assert.equal(Boolean(rootTopLeft), true);
    if (rootTopLeft) {
      const boxTL = game.ui.layout(rootTopLeft.node.id);
      assert.equal(boxTL.x < 100, true);
      assert.equal(boxTL.y < 250, true);
    }
    const afterBridgeEvents = parseOotrEvents(game).filter((e) => e.type === "toast_settings").length;
    assert.equal(afterBridgeEvents, beforeBridgeEvents);

    // Turning toasts_enabled OFF via bridge payload immediately clears active HUD toasts and suppresses pickups
    game.setSetting(
      "ootr_bridge_inline",
      JSON.stringify({ seq: 3, toasts_enabled: false, toast_placement: 2 }),
    );
    await game.frames(3);
    assert.equal(game.ui.text().includes("+6 Rupees"), false);

    game.takeItem("Item_Boomerang", 1, "event");
    await game.frames(3);
    assert.equal(game.ui.text().includes("Boomerang"), false);

    // Turning toasts_enabled back ON via bridge payload restores HUD item toasts immediately
    game.setSetting(
      "ootr_bridge_inline",
      JSON.stringify({ seq: 4, toasts_enabled: true, toast_placement: 0 }),
    );
    await game.frames(2);
    game.takeItem("Item_Hammer", 1, "pickedUp");
    await game.frames(3);
    assert.equal(game.ui.text().includes("Megaton Hammer"), true);
  },

  "bridges Archipelago grants idempotently and emits checked/slot events": async (game, assert) => {
    game.enterMap("KokiriForest_Child").setPlayer({
      life: 12,
      maxLife: 12,
      rupees: 10,
      position: { x: -75, y: 117, z: -4 },
    });
    game.setState({ mode: "play" });
    game.loadSlot(0);
    await game.frames(3);

    // Record a check in slot 0 and verify event emitted
    game.checkPlace("00a1b2c3d4e5f607");
    await game.frames(2);
    const checkedEvs = parseOotrEvents(game).filter((e) => e.type === "checked");
    assert.equal(checkedEvs.length, 1);
    assert.equal(checkedEvs[0]?.location, "KokiriForest_Child/00a1b2c3d4e5f607");

    // Push an Archipelago grant + toast payload into the running mod
    game.setSetting(
      "ootr_bridge_inline",
      JSON.stringify({
        seq: 7,
        grants: [{ key: "ap-item-0001", item: "Item_Hookshot", count: 1, sender: "ZeldaPlayer" }],
        toasts: [{ key: "toast-7", text: "Connected to Archipelago room", seconds: 3 }],
      }),
    );
    await game.frames(6);

    assert.equal(game.ui.text().includes("Received Hookshot"), true);
    assert.equal(game.ui.text().includes("from ZeldaPlayer"), true);

    // Verify grant reached FakeGame queue and emitted grant_ack
    assert.equal(game.grants.length, 1);
    assert.equal(game.grants[0]?.item, "Item_Hookshot");
    assert.equal(game.grants[0]?.key, "ap-item-0001");
    const acks = parseOotrEvents(game).filter((e) => e.type === "grant_ack");
    assert.equal(acks.length, 1);
    assert.equal(acks[0]?.result, "given");

    // Replaying the same grant key is deduplicated
    game.setSetting(
      "ootr_bridge_inline",
      JSON.stringify({
        seq: 8,
        grants: [{ key: "ap-item-0001", item: "Item_Hookshot", count: 1 }],
      }),
    );
    await game.frames(3);
    assert.equal(game.grants.length, 1);
  },

  "triggers non-duplicate toasts for Medallions, Stones, Tunics, Boots, Songs, Keys (null slot), Souls, Traps, and honors toast_duration":
    async (game, assert) => {
      // New Game: slot is null (never saved yet), in play mode
      game.enterMap("ForestTemple_Boss").setPlayer({
        life: 12,
        maxLife: 12,
        rupees: 0,
        position: { x: 0, y: 0, z: 0 },
      });
      game.setState({ mode: "play" });
      game.setFlag("DungeonInfo.ForestTemple.SmallKeyNum", 0);
      game.setHeld("Armor_Adult_Goron", 0);
      game.setHeld("Armor_Adult_Zora", 0);
      game.setHeld("Armor_Adult_HeavyBoot", 0);
      game.setHeld("Item_Medal_Forest", 0);
      game.setHeld("Item_Stone_Forest", 0);
      await game.frames(40); // Let 0.5s baseline poll initialize with slot === null

      // Register seed_actors for Song Harp and Shadow Map Ice Trap
      game.setSetting(
        "ootr_bridge_inline",
        JSON.stringify({
          seq: 10,
          toast_duration: 2,
          seed_actors: {
            Obj_RandoOnce_bolero: { actor: "Obj_Rando_Item_Melody_FireBolero", label: "Bolero of Fire" },
            Obj_RandoOnce_trapmap: { actor: "Item_Trap_ShadowMap", label: "Trap: Shadow Temple Map" },
          },
        }),
      );
      await game.frames(3);

      // 1. Forest Medallion via IsGet flag (even if items.granted never fires!)
      game.setFlag("IsGet.Item_Medal_Forest", true);
      await game.frames(35);
      assert.equal(game.ui.text().includes("Forest Medallion"), true, `expected Forest Medallion in: ${game.ui.text()}`);

      // 2. Goron Tunic via Obj_Armor_Goron label alias + Zora Tunic via held() delta
      game.takeItem("Obj_Armor_Goron", 1, "bought");
      await game.frames(3);
      assert.equal(game.ui.text().includes("Goron Tunic"), true, `expected Goron Tunic in: ${game.ui.text()}`);
      assert.equal(game.ui.text().includes("Armor Goron"), false, `unexpected Armor Goron in: ${game.ui.text()}`);

      game.setHeld("Armor_Adult_Zora", 1);
      await game.frames(35);
      assert.equal(game.ui.text().includes("Zora Tunic"), true, `expected Zora Tunic in: ${game.ui.text()}`);

      // 3. Iron Boots via held() delta + Kokiri's Emerald via sequence grant (after grace period)
      await game.frames(100); // > 1.5s past title exit
      game.setHeld("Armor_Adult_HeavyBoot", 1);
      await game.frames(35);
      assert.equal(game.ui.text().includes("Iron Boots"), true, `expected Iron Boots in: ${game.ui.text()}`);

      game.takeItem("Item_Stone_Forest", 1, "sequence");
      await game.frames(3);
      assert.equal(game.ui.text().includes("Kokiri's Emerald"), true, `expected Kokiri's Emerald in: ${game.ui.text()}`);

      // 4. Vanilla Dungeon Small Key with slot === null (New Game before save+reload)
      game.setFlag("DungeonInfo.ForestTemple.SmallKeyNum", 1);
      await game.frames(35);
      assert.equal(
        game.ui.text().includes("Small Key (Forest Temple)"),
        true,
        `expected Small Key (Forest Temple) in: ${game.ui.text()}`,
      );

      // 5. Boss Soul via IsGet.* flag (zero items.granted!)
      game.setFlag("IsGet.Item_Soul_Gohma", true);
      await game.frames(35);
      assert.equal(game.ui.text().includes("Soul of Queen Gohma"), true, `expected Soul of Queen Gohma in: ${game.ui.text()}`);

      // 6. Randomized Song Harp (Obj_RandoOnce -> Item_Melody_FireBolero) + follow-up IsGet flag deduplicates
      game.takeItem("Obj_RandoOnce_bolero", 1, "pickedUp");
      game.setFlag("IsGet.Item_Melody_FireBolero", true);
      await game.frames(35);
      assert.equal(game.ui.text().includes("Bolero of Fire"), true, `expected Bolero of Fire in: ${game.ui.text()}`);
      assert.equal(
        game.ui.text().includes("Ocarina melody learned"),
        true,
        `expected Ocarina melody learned in: ${game.ui.text()}`,
      );

      // 7. Shadow Temple Map Ice Trap toasts cleanly as Ice Trap (NOT real Dungeon Map!)
      game.takeItem("Obj_RandoOnce_trapmap", 1, "pickedUp");
      await game.frames(3);
      assert.equal(game.ui.text().includes("Ice Trap"), true, `expected Ice Trap in: ${game.ui.text()}`);
      assert.equal(game.ui.text().includes("Fake item trap"), true, `expected Fake item trap in: ${game.ui.text()}`);

      // 8. Dynamic toast_duration expiry: toast_duration is 2s (index 0) -> expires after 2.5s (150 frames)
      await game.frames(150);
      assert.equal(game.ui.text().includes("Ice Trap"), false, `expected Ice Trap expired in: ${game.ui.text()}`);

      // Direct setting change to index 4 (6s) emits toast_settings with toast_duration: 6
      game.setSetting("toast_duration", 4);
      await game.frames(3);
      const durEvents = parseOotrEvents(game).filter((e) => e.type === "toast_settings");
      assert.equal(durEvents.length >= 1, true, "expected toast_settings event");
      assert.equal(durEvents[durEvents.length - 1]?.toast_duration, 6, "expected toast_duration 6");
      assert.equal(durEvents[durEvents.length - 1]?.toast_duration_index, 4, "expected toast_duration_index 4");

      // With 6s duration, a new toast is STILL visible after 2.5s (150 frames), and gone after 6.5s (+260 frames)
      game.takeItem("Weapon_Shield_Mirror", 1, "event");
      await game.frames(3);
      assert.equal(game.ui.text().includes("Mirror Shield"), true, `expected Mirror Shield in: ${game.ui.text()}`);
      await game.frames(150);
      assert.equal(game.ui.text().includes("Mirror Shield"), true, `expected Mirror Shield still visible at 2.5s`);
      await game.frames(260);
      assert.equal(game.ui.text().includes("Mirror Shield"), false, `expected Mirror Shield expired at 6.5s`);
    },
} satisfies Tests;
