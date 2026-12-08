// OoTR In-Game Toasts entry point for Longshot 4.0.0 (API 0.1) — headless toast + AP grant bridge.

import { has } from "longshot";
import { state, update } from "longshot/game";
import { applyBridgeState, startBridge, syncBridgeFile } from "./bridge.ts";
import { getSnapshot, loadSaveChecks, refreshInventoryFromGame } from "./store.ts";
import { startUi } from "./ui.tsx";

loadSaveChecks();
startBridge();
startUi();

// Refresh inventory snapshot once on entering play and periodically (every ~2s of play)
// so held() is never hammered on every frame.
if (has("game.update")) {
  let elapsed = 2.0;
  update.on((f) => {
    if (has("game.state") && state().mode !== "play") {
      return;
    }
    elapsed += f.dt > 0 ? f.dt : 1 / 60;
    if (elapsed >= 2.0) {
      elapsed = 0;
      refreshInventoryFromGame();
    }
  });
}

export { applyBridgeState, getSnapshot, syncBridgeFile };
