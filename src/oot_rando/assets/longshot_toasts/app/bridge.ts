// Slot-bound Archipelago & OoTR bridge coordinator + universal in-game item toast router over Longshot 4.0.0:
// - Offline & Online: hooks items.granted + DungeonInfo deltas + bridge_state.json + seed_actors.json
// - Deduplicates bundle containers (Obj_Rupee_Green + Obj_RandoOnce_<hex>), bag auto-fills, and AP mailbox grants
// - Renders 32x32 item icons for all OoT Remake items, songs, dungeon keys, souls, traps, and Archipelago items.

import { NotFoundError, has } from "longshot";
import files from "longshot/files";
import { state } from "longshot/game";
import { checked, grant, granted } from "longshot/items";
import log from "longshot/log";
import settings, { changed } from "longshot/settings";
import { save } from "longshot/storage";
import { every, now } from "longshot/time";
import type { ItemVisual, SeedActorMap } from "./icons.ts";
import {
  resolveCanonicalDedupKey,
  resolveCoalesceGroup,
  resolveItemLabel,
  resolveItemVisual,
  unwrapDerivedActor,
} from "./icons.ts";
import type { BridgeStatePayload, BridgeToastEntry, InventoryDelta } from "./store.ts";
import {
  clearActiveToasts,
  emitEvent,
  enqueueToast,
  getActiveToastByKey,
  getSeedActors,
  getSnapshot,
  hasProcessedGrant,
  hasSeenToast,
  markProcessedGrant,
  markSeenToast,
  notifySlotChanged,
  pruneExpiredToasts,
  pushFeed,
  recordCheck,
  refreshInventoryFromGame,
  retimeActiveToasts,
  setSeedActors,
  updateFromBridge,
} from "./store.ts";

const BRIDGE_PATH = "src/bridge_state.json";
const SEED_ACTORS_PATH = "src/seed_actors.json";

export const TOAST_DURATION_SECONDS = [2, 3, 4, 5, 6, 8, 10] as const;
const DEFAULT_TOAST_DURATION_INDEX = 2;

export function resolveToastDurationIndexFromSeconds(seconds: number): number {
  let bestIdx = DEFAULT_TOAST_DURATION_INDEX;
  let bestDiff = Number.POSITIVE_INFINITY;
  for (let i = 0; i < TOAST_DURATION_SECONDS.length; i += 1) {
    const diff = Math.abs(TOAST_DURATION_SECONDS[i] - seconds);
    if (diff < bestDiff) {
      bestDiff = diff;
      bestIdx = i;
    }
  }
  return bestIdx;
}

export function currentToastDurationIndex(): number {
  const raw = settings.get("toast_duration");
  const idx = typeof raw === "number" && Number.isFinite(raw) ? Math.trunc(raw) : DEFAULT_TOAST_DURATION_INDEX;
  return Math.max(0, Math.min(TOAST_DURATION_SECONDS.length - 1, idx));
}

export function currentToastDurationSeconds(): number {
  return TOAST_DURATION_SECONDS[currentToastDurationIndex()] ?? 4;
}

const SUPPRESSED_REASONS: ReadonlySet<string> = new Set([
  "used",
  "sold",
  "putBack",
  "broke",
  "museumReturn",
]);

const SILENT_INTERNAL_ACTORS: ReadonlySet<string> = new Set([
  "Pouch_Amiibo",
  "Item_Wallet_Small",
  "Armor_Adult_Normal",
  "Obj_Armor_Child_Normal",
  "Item_BulletBag_Small",
  "Item_Quiver_Small",
  "Item_Rando_Nothing",
]);

const BAG_AUTOFILL_AMMO: { readonly [actor: string]: string } = {
  Item_BombBag_Small: "Item_Bomb",
  Item_BombBag_Medium: "Item_Bomb",
  Item_BombBag_Large: "Item_Bomb",
  Weapon_Range_Bow: "Item_Arrow_Normal",
  Item_Range_Bow: "Item_Arrow_Normal",
  Item_Quiver_Medium: "Item_Arrow_Normal",
  Item_Quiver_Large: "Item_Arrow_Normal",
  Weapon_Range_SlingShot: "Item_DekuSeed",
  Item_Range_SlingShot: "Item_DekuSeed",
  Item_BulletBag_Medium: "Item_DekuSeed",
  Item_BulletBag_Large: "Item_DekuSeed",
  Item_StickBag_Medium: "Item_DekuStick",
  Item_StickBag_Large: "Item_DekuStick",
  Item_NutBag_Medium: "Item_DekuNut",
  Item_NutBag_Large: "Item_DekuNut",
};

const BUNDLE_DEDUPE_WINDOW_MS = 160;
const COALESCE_WINDOW_MS = 1500;
const BAG_AUTOFILL_WINDOW_MS = 350;
const AP_DEDUPE_WINDOW_MS = 5000;
const DUNGEON_GRANT_SUPPRESS_MS = 2500;
const DELTA_DEDUPE_WINDOW_MS = 2500;
const SEQUENCE_GRACE_MS = 1500;

let reading = false;
let resyncWanted = false;
const suppressNextToastSettingEmit = new Set<string>();
let lastDiskSize: number | null = null;
let lastSeedActorsSize: number | null = null;
let lastDiskSeq = 0;

let lastTitleExitOrLoadMs = -1_000_000;
let wasOnTitle = false;
const lastBaseGrantByActor = new Map<string, { amount: number; atMs: number }>();
const pendingBundleCreditByBase = new Map<string, { amount: number; atMs: number }>();
const suppressAmmoUntilMs = new Map<string, number>();
const recentDungeonGrantAtMs = new Map<string, number>();
const recentApToastByActor = new Map<string, { key: string; atMs: number }>();
const recentInGameToastByActor = new Map<string, { key: string; title: string; visual: ItemVisual; atMs: number }>();

function toastsEnabled(): boolean {
  return Boolean(settings.get("toasts_enabled"));
}

function showRichToast(opts: {
  readonly key?: string;
  readonly title: string;
  readonly subtitle?: string;
  readonly visual: ItemVisual;
  readonly seconds?: number;
  readonly coalescedTotal?: number;
}): void {
  if (!toastsEnabled()) {
    return;
  }
  const title = opts.title.trim();
  if (!title) {
    return;
  }
  const durationSec = typeof opts.seconds === "number" && Number.isFinite(opts.seconds)
    ? opts.seconds
    : currentToastDurationSeconds();
  const durationMs = Math.round(durationSec * 1000);
  enqueueToast({
    key: opts.key,
    title,
    subtitle: opts.subtitle,
    visual: opts.visual,
    durationMs,
    coalescedTotal: opts.coalescedTotal,
  });
}

function parseSeedActors(raw: unknown): SeedActorMap | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const out: { [actor: string]: { actor: string; label?: string } } = {};
  for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
    if (!k || !v || typeof v !== "object" || Array.isArray(v)) {
      continue;
    }
    const rec = v as { actor?: unknown; label?: unknown };
    if (typeof rec.actor === "string" && rec.actor.trim()) {
      out[k] = {
        actor: rec.actor.trim(),
        label: typeof rec.label === "string" && rec.label.trim() ? rec.label.trim() : undefined,
      };
    }
  }
  return out;
}

export async function syncSeedActorsFile(): Promise<void> {
  if (!files.exists(SEED_ACTORS_PATH)) {
    return;
  }
  try {
    lastSeedActorsSize = files.size(SEED_ACTORS_PATH);
    const parsed = await files.json(SEED_ACTORS_PATH);
    const map = parseSeedActors(parsed);
    if (map) {
      setSeedActors(map);
    }
  } catch (err) {
    if (!(err instanceof NotFoundError)) {
      log.warn(`seed_actors.json read error: ${err instanceof Error ? err.message : String(err)}`);
    }
  }
}

function handleBridgeToast(toast: BridgeToastEntry): void {
  const present = now();
  const seedActors = getSeedActors();
  const actor = typeof toast.actor === "string" && toast.actor.trim() ? toast.actor.trim() : undefined;
  const canonical = actor ? unwrapDerivedActor(actor, seedActors).canonical : undefined;
  const seconds = typeof toast.seconds === "number" ? toast.seconds : currentToastDurationSeconds();

  let subtitle = toast.subtitle;
  if (!subtitle && toast.sender) {
    subtitle = `from ${toast.sender}`;
  }

  // If in-game ap_mailbox already fired granted.on for this exact actor moments ago, upgrade that toast in-place!
  if (canonical) {
    const dedupKey = resolveCanonicalDedupKey(canonical);
    const recentInGame = recentInGameToastByActor.get(canonical) ?? recentInGameToastByActor.get(dedupKey);
    if (recentInGame && present - recentInGame.atMs <= AP_DEDUPE_WINDOW_MS) {
      showRichToast({
        key: recentInGame.key,
        title: toast.text,
        subtitle,
        visual: resolveItemVisual(actor ?? canonical, seedActors),
        seconds,
      });
      recentApToastByActor.set(canonical, { key: recentInGame.key, atMs: present });
      recentApToastByActor.set(dedupKey, { key: recentInGame.key, atMs: present });
      return;
    }
  }

  const key = toast.key || (canonical ? `ap:${canonical}:${present}` : undefined);
  const visual: ItemVisual = actor
    ? resolveItemVisual(actor, seedActors)
    : { kind: "image", src: "images/AP_Item.png" };

  showRichToast({
    key,
    title: toast.text,
    subtitle,
    visual,
    seconds,
  });

  if (canonical && key) {
    recentApToastByActor.set(canonical, { key, atMs: present });
    recentApToastByActor.set(resolveCanonicalDedupKey(canonical), { key, atMs: present });
  }
}

function recordRecentInGameToast(canonical: string, entry: { key: string; title: string; visual: ItemVisual; atMs: number }): void {
  recentInGameToastByActor.set(canonical, entry);
  const dedupKey = resolveCanonicalDedupKey(canonical);
  if (dedupKey !== canonical) {
    recentInGameToastByActor.set(dedupKey, entry);
  }
}

function recordDungeonGrantFamily(canonical: string, present: number): void {
  if (canonical.startsWith("Item_Trap_")) {
    return;
  }
  if (
    canonical.startsWith("Item_KeyRing_") ||
    canonical.startsWith("Item_SmallKey_") ||
    canonical.startsWith("Item_Dungeon_SmallKey")
  ) {
    recentDungeonGrantAtMs.set("SmallKey", present);
  } else if (canonical.startsWith("Item_BossKey_") || canonical.startsWith("Item_Dungeon_BossKey")) {
    recentDungeonGrantAtMs.set("BossKey", present);
  } else if (canonical.startsWith("Item_Map_") || canonical.startsWith("Item_Dungeon_Map")) {
    recentDungeonGrantAtMs.set("Map", present);
  } else if (canonical.startsWith("Item_Compass_") || canonical.startsWith("Item_Dungeon_Compass")) {
    recentDungeonGrantAtMs.set("Compass", present);
  }
}

function syncTitleTransition(present: number): boolean {
  if (!has("game.state")) {
    return false;
  }
  const st = state();
  if (st.mode === "title") {
    wasOnTitle = true;
    return true;
  }
  if (wasOnTitle) {
    wasOnTitle = false;
    lastTitleExitOrLoadMs = present;
  }
  return Boolean(st.loading);
}

function handleInventoryDeltas(deltas: readonly InventoryDelta[]): void {
  const present = now();
  if (syncTitleTransition(present)) {
    return;
  }
  if (deltas.length === 0 || !toastsEnabled()) {
    return;
  }
  const seedActors = getSeedActors();
  for (const d of deltas) {
    const actor = d.actor.trim();
    if (!actor || SILENT_INTERNAL_ACTORS.has(actor) || actor.startsWith("Item_Prog_")) {
      continue;
    }
    const dedupKey = resolveCanonicalDedupKey(actor);
    const recentInGame = recentInGameToastByActor.get(actor) ?? recentInGameToastByActor.get(dedupKey);
    if (recentInGame && present - recentInGame.atMs <= DELTA_DEDUPE_WINDOW_MS) {
      continue;
    }
    const recentAp = recentApToastByActor.get(actor) ?? recentApToastByActor.get(dedupKey);
    if (recentAp && present - recentAp.atMs <= AP_DEDUPE_WINDOW_MS) {
      continue;
    }

    if (actor.startsWith("Item_Dungeon_")) {
      let kind = "";
      if (actor.startsWith("Item_Dungeon_SmallKey_")) kind = "SmallKey";
      else if (actor.startsWith("Item_Dungeon_BossKey_")) kind = "BossKey";
      else if (actor.startsWith("Item_Dungeon_Map_")) kind = "Map";
      else if (actor.startsWith("Item_Dungeon_Compass_")) kind = "Compass";
      const lastPouchGrant = kind ? recentDungeonGrantAtMs.get(kind) : undefined;
      if (lastPouchGrant !== undefined && present - lastPouchGrant <= DUNGEON_GRANT_SUPPRESS_MS) {
        continue;
      }
      const title = resolveItemLabel(actor, d.delta, seedActors);
      const visual = resolveItemVisual(actor, seedActors);
      const key = `dungeon:${actor}`;
      showRichToast({ key, title, visual });
      recordRecentInGameToast(actor, { key, title, visual, atMs: present });
      continue;
    }

    if (actor.startsWith("Item_Trap_")) {
      const title = resolveItemLabel(actor, 1, seedActors);
      const visual = resolveItemVisual(actor, seedActors);
      const key = `trap:${actor}:${Math.floor(present / 1000)}`;
      showRichToast({ key, title, subtitle: "Fake item trap", visual });
      recordRecentInGameToast(actor, { key, title, visual, atMs: present });
      continue;
    }

    recordDungeonGrantFamily(actor, present);

    const label = resolveItemLabel(actor, d.delta, seedActors);
    const visual = resolveItemVisual(actor, seedActors);
    const subtitle = actor.startsWith("Item_Melody_") ? "Ocarina melody learned" : undefined;
    const toastKey = `grant:${dedupKey}`;
    showRichToast({ key: toastKey, title: label, subtitle, visual });
    recordRecentInGameToast(actor, { key: toastKey, title: label, visual, atMs: present });
  }
}

function handleItemGrantedToast(e: {
  readonly item: string;
  readonly count: number;
  readonly reason: string;
  readonly mod?: string;
  readonly key?: string;
}): void {
  const present = now();
  if (syncTitleTransition(present)) {
    return;
  }
  if (e.count <= 0 || SUPPRESSED_REASONS.has(e.reason)) {
    return;
  }
  if (e.reason === "sequence" && present - lastTitleExitOrLoadMs < SEQUENCE_GRACE_MS) {
    return;
  }
  const rawItem = e.item.trim();
  if (!rawItem || SILENT_INTERNAL_ACTORS.has(rawItem) || rawItem.startsWith("Item_Prog_")) {
    return;
  }
  // Grants issued directly by our own bridge.ts items.grant() handler already emit a rich AP toast with sender info
  if (e.mod === "ootr/toasts" || (e.key && hasProcessedGrant(e.key))) {
    return;
  }

  const seedActors = getSeedActors();
  const unwrapped = unwrapDerivedActor(rawItem, seedActors);
  const canonical = unwrapped.canonical;
  const dedupKey = resolveCanonicalDedupKey(canonical);

  if (SILENT_INTERNAL_ACTORS.has(canonical) || canonical.startsWith("Item_Prog_")) {
    return;
  }

  // Ice Traps / Fake Items: never pollute dungeon/item trackers; always toast clearly as Ice Trap
  if (canonical.startsWith("Item_Trap_")) {
    const recentTrap = recentInGameToastByActor.get(canonical);
    if (recentTrap && present - recentTrap.atMs <= 1000) {
      return;
    }
    const label = resolveItemLabel(rawItem, 1, seedActors);
    const visual = resolveItemVisual(rawItem, seedActors);
    const toastKey = `trap:${canonical}:${Math.floor(present / 1000)}`;
    showRichToast({
      key: toastKey,
      title: label,
      subtitle: "Fake item trap",
      visual,
    });
    recordRecentInGameToast(canonical, { key: toastKey, title: label, visual, atMs: present });
    return;
  }

  recordDungeonGrantFamily(canonical, present);

  // Track bag/bow/slingshot acquisitions to suppress automatic IsItemStockMaxIfGet ammo fill on the same frame
  const autoAmmo = BAG_AUTOFILL_AMMO[canonical];
  if (autoAmmo) {
    suppressAmmoUntilMs.set(autoAmmo, present + BAG_AUTOFILL_WINDOW_MS);
  }

  const suppressUntil = suppressAmmoUntilMs.get(canonical);
  if (suppressUntil !== undefined && present <= suppressUntil) {
    return;
  }

  // Deduplicate AP mailbox grants if bridge_state.json already displayed the rich AP toast for this actor
  if (e.reason === "event") {
    const recentAp = recentApToastByActor.get(canonical) ?? recentApToastByActor.get(dedupKey);
    if (recentAp && present - recentAp.atMs <= AP_DEDUPE_WINDOW_MS) {
      return;
    }
  }

  // Deduplicate Ocarina songs when Obj_RandoOnce_* pickup already toasted before "learned" fires
  if (canonical.startsWith("Item_Melody_")) {
    const recentSong = recentInGameToastByActor.get(canonical) ?? recentInGameToastByActor.get(dedupKey);
    if (recentSong && present - recentSong.atMs <= DELTA_DEDUPE_WINDOW_MS) {
      return;
    }
  }

  // Same-frame bundle container deduplication + rapid repeatable pickup coalescing
  if (unwrapped.isBundleContainer && unwrapped.bundleBase && unwrapped.bundleAmount) {
    const baseRec = lastBaseGrantByActor.get(unwrapped.bundleBase);
    if (baseRec && present - baseRec.atMs <= BUNDLE_DEDUPE_WINDOW_MS) {
      // Base BundleActor already fired on this frame and credited the exact count; avoid double-counting!
      return;
    }
    const effectiveCount = unwrapped.bundleAmount * e.count;
    pendingBundleCreditByBase.set(unwrapped.bundleBase, { amount: effectiveCount, atMs: present });
    const group = resolveCoalesceGroup(canonical);
    if (group) {
      const key = `pickup:${group.family}`;
      const active = getActiveToastByKey(key);
      const canCoalesce = Boolean(active && present - active.createdAtMs <= COALESCE_WINDOW_MS * 3);
      const total = (canCoalesce ? (active?.coalescedTotal ?? 0) : 0) + effectiveCount;
      const unit = total === 1 ? group.unitSingular : group.unitPlural;
      showRichToast({
        key,
        title: `+${total} ${unit}`,
        visual: group.visualForTotal(total),
        coalescedTotal: total,
      });
      return;
    }
  } else {
    const pendingCredit = pendingBundleCreditByBase.get(canonical);
    if (pendingCredit && present - pendingCredit.atMs <= BUNDLE_DEDUPE_WINDOW_MS) {
      pendingBundleCreditByBase.delete(canonical);
      return;
    }
    if (
      canonical === "Obj_Rupee_Green" ||
      canonical === "Item_Bomb" ||
      canonical === "Item_Bombchu" ||
      canonical === "Item_Arrow_Normal" ||
      canonical === "Item_DekuNut" ||
      canonical === "Item_DekuSeed" ||
      canonical === "Item_DekuStick" ||
      canonical === "Obj_Heart"
    ) {
      lastBaseGrantByActor.set(canonical, { amount: e.count, atMs: present });
    }
  }

  const group = resolveCoalesceGroup(canonical);
  if (group) {
    const key = `pickup:${group.family}`;
    const active = getActiveToastByKey(key);
    const total = (active?.coalescedTotal ?? 0) + e.count;
    const unit = total === 1 ? group.unitSingular : group.unitPlural;
    showRichToast({
      key,
      title: `+${total} ${unit}`,
      visual: group.visualForTotal(total),
      coalescedTotal: total,
    });
    return;
  }

  const label = resolveItemLabel(rawItem, e.count, seedActors);
  const visual = resolveItemVisual(rawItem, seedActors);
  const subtitle =
    e.reason === "bought"
      ? "Purchased"
      : e.reason === "learned" || canonical.startsWith("Item_Melody_")
        ? "Ocarina melody learned"
        : rawItem.startsWith("Item_AP_") || canonical.startsWith("Item_AP_")
          ? "Sent via Archipelago"
          : undefined;
  const toastKey = `grant:${dedupKey}`;
  showRichToast({
    key: toastKey,
    title: label,
    subtitle,
    visual,
  });
  recordRecentInGameToast(canonical, { key: toastKey, title: label, visual, atMs: present });
}

export async function applyBridgeState(raw: unknown): Promise<void> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return;
  }
  const data = raw as BridgeStatePayload;
  const seq = typeof data.seq === "number" && Number.isFinite(data.seq) ? Math.trunc(data.seq) : 0;

  // Apply toast settings carried in bridge_state.json so Longshot's own OptionsFile persists them race-free
  // and <ToastOverlay /> reacts immediately even if HOS_CONTROL option_set timed out.
  if (typeof data.toasts_enabled === "boolean") {
    if (Boolean(settings.get("toasts_enabled")) !== data.toasts_enabled) {
      suppressNextToastSettingEmit.add("toasts_enabled");
      settings.set("toasts_enabled", data.toasts_enabled);
    }
    if (!data.toasts_enabled) {
      clearActiveToasts();
    }
  }
  if (typeof data.toast_placement === "number" && Number.isFinite(data.toast_placement)) {
    const clamped = Math.max(0, Math.min(5, Math.trunc(data.toast_placement)));
    if (Number(settings.get("toast_placement") ?? 0) !== clamped) {
      suppressNextToastSettingEmit.add("toast_placement");
      settings.set("toast_placement", clamped);
    }
  }
  let nextDurationIdx: number | null = null;
  if (typeof data.toast_duration_index === "number" && Number.isFinite(data.toast_duration_index)) {
    nextDurationIdx = Math.max(0, Math.min(TOAST_DURATION_SECONDS.length - 1, Math.trunc(data.toast_duration_index)));
  } else if (typeof data.toast_duration === "number" && Number.isFinite(data.toast_duration)) {
    nextDurationIdx = resolveToastDurationIndexFromSeconds(data.toast_duration);
  }
  if (nextDurationIdx !== null) {
    if (currentToastDurationIndex() !== nextDurationIdx) {
      suppressNextToastSettingEmit.add("toast_duration");
      settings.set("toast_duration", nextDurationIdx);
    }
    retimeActiveToasts((TOAST_DURATION_SECONDS[nextDurationIdx] ?? 4) * 1000);
  }

  if (data.seed_actors) {
    const inlineActors = parseSeedActors(data.seed_actors);
    if (inlineActors) {
      setSeedActors({ ...getSeedActors(), ...inlineActors });
    }
  }

  updateFromBridge(seq, data.tracker);

  if (Array.isArray(data.toasts)) {
    for (const toast of data.toasts) {
      if (!toast || typeof toast.text !== "string") {
        continue;
      }
      const dedupeKey = toast.key || `${seq}:${toast.text}`;
      if (hasSeenToast(dedupeKey)) {
        continue;
      }
      markSeenToast(dedupeKey);
      handleBridgeToast(toast);
    }
  }

  if (Array.isArray(data.grants) && has("items.grant")) {
    for (const entry of data.grants) {
      if (!entry || typeof entry.item !== "string" || typeof entry.key !== "string") {
        continue;
      }
      const key = entry.key.trim();
      const item = entry.item.trim();
      if (!key || key.length > 200 || !item || hasProcessedGrant(key)) {
        continue;
      }
      markProcessedGrant(key);
      const count = Math.min(999, Math.max(1, Math.trunc(entry.count ?? 1)));
      try {
        const result = await grant(item, { count, key });
        const slot = getSnapshot().slot;
        emitEvent({ type: "grant_ack", key, item, count, result, slot });
        if (result === "given") {
          refreshInventoryFromGame();
          const seedActors = getSeedActors();
          const canonical = unwrapDerivedActor(item, seedActors).canonical;
          const itemLabel = entry.label?.trim() || resolveItemLabel(item, count, seedActors);
          const fromText = entry.sender ? `from ${entry.sender}` : undefined;
          const subtitle = fromText;
          const seconds = currentToastDurationSeconds();
          pushFeed("ap", `Received ${itemLabel}${entry.sender ? ` from ${entry.sender}` : ""}`);
          showRichToast({
            key: `ap:${key}`,
            title: `Received ${itemLabel}`,
            subtitle,
            visual: resolveItemVisual(item, seedActors),
            seconds,
          });
          recentApToastByActor.set(canonical, { key: `ap:${key}`, atMs: now() });
          recentApToastByActor.set(resolveCanonicalDedupKey(canonical), { key: `ap:${key}`, atMs: now() });
        }
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        log.warn(`bridge grant failed for ${item} (${key}): ${message}`);
        emitEvent({ type: "grant_ack", key, item, count, result: "error", error: message, slot: getSnapshot().slot });
      }
    }
  }
}

export async function syncBridgeFile(): Promise<void> {
  if (reading) {
    resyncWanted = true;
    return;
  }
  if (!files.exists(BRIDGE_PATH)) {
    return;
  }
  reading = true;
  try {
    do {
      resyncWanted = false;
      lastDiskSize = files.size(BRIDGE_PATH);
      const parsed = await files.json(BRIDGE_PATH);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        const seq = typeof (parsed as { seq?: unknown }).seq === "number" ? (parsed as { seq: number }).seq : 0;
        lastDiskSeq = Math.max(lastDiskSeq, seq);
      }
      await applyBridgeState(parsed);
    } while (resyncWanted);
  } catch (err) {
    if (!(err instanceof NotFoundError)) {
      log.warn(`bridge_state.json read error: ${err instanceof Error ? err.message : String(err)}`);
    }
  } finally {
    reading = false;
  }
}

export function startBridge(): void {
  if (has("storage.save.loaded")) {
    save.loaded.on(({ slot }) => {
      lastTitleExitOrLoadMs = now();
      notifySlotChanged(slot);
      refreshInventoryFromGame();
    });
  }

  if (has("items.checked")) {
    checked.on((e) => {
      if (e.resets) {
        return;
      }
      recordCheck(e.location);
      emitEvent({
        type: "checked",
        location: e.location,
        resets: e.resets,
        slot: getSnapshot().slot,
      });
    });
  }

  if (has("items.granted")) {
    granted.on((e) => {
      const deltas = refreshInventoryFromGame();
      handleItemGrantedToast(e);
      handleInventoryDeltas(deltas);
      pushFeed("grant", `${e.count}x ${e.item} (${e.reason})`);
      emitEvent({
        type: "granted",
        item: e.item,
        count: e.count,
        reason: e.reason,
        mod: e.mod ?? null,
        key: e.key ?? null,
        slot: getSnapshot().slot,
      });
    });
  }

  changed.on(({ id }) => {
    if (id === "ootr_bridge_seq") {
      void syncSeedActorsFile();
      void syncBridgeFile();
    } else if (id === "ootr_bridge_inline") {
      const text = String(settings.get("ootr_bridge_inline") ?? "").trim();
      if (text) {
        try {
          void applyBridgeState(JSON.parse(text));
        } catch (err) {
          log.warn(`invalid ootr_bridge_inline JSON: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
    } else if (id === "toasts_enabled" || id === "toast_placement" || id === "toast_duration") {
      if (id === "toast_duration") {
        retimeActiveToasts(currentToastDurationSeconds() * 1000);
      }
      if (suppressNextToastSettingEmit.delete(id)) {
        return;
      }
      emitEvent({
        type: "toast_settings",
        toasts_enabled: Boolean(settings.get("toasts_enabled")),
        toast_placement: Number(settings.get("toast_placement") ?? 0),
        toast_duration: currentToastDurationSeconds(),
        toast_duration_index: currentToastDurationIndex(),
      });
    }
  });

  every(0.25, () => {
    pruneExpiredToasts();
  });

  every(0.5, () => {
    const deltas = refreshInventoryFromGame();
    handleInventoryDeltas(deltas);

    const seedSizeNow = files.size(SEED_ACTORS_PATH);
    if (seedSizeNow !== null && seedSizeNow !== lastSeedActorsSize) {
      void syncSeedActorsFile();
    }

    const sizeNow = files.size(BRIDGE_PATH);
    const seqSetting = Number(settings.get("ootr_bridge_seq") ?? 0);
    if ((sizeNow !== null && sizeNow !== lastDiskSize) || seqSetting > lastDiskSeq) {
      void syncBridgeFile();
    }
  });

  emitEvent({ type: "ready", version: "0.2.0", slot: getSnapshot().slot });
  void syncSeedActorsFile();
  void syncBridgeFile();
}
