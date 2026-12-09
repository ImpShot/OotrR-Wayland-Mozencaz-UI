// ImpShot Companion entry point for Longshot 4.0.0 (API 0.1) — headless toast + AP grant bridge.

import { applyBridgeState, startBridge, syncBridgeFile } from "./bridge.ts";
import { getSnapshot, loadSaveChecks } from "./store.ts";
import { startUi } from "./ui.tsx";

loadSaveChecks();
startBridge();
startUi();

export { applyBridgeState, getSnapshot, syncBridgeFile };
