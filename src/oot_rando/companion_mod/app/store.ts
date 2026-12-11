// Reactive companion state store + HOS_CONTROL [IMPSHOT_EVENT] emitter + per-save persistence + active HUD toast queue.

import { has } from "longshot";
import dev from "longshot/dev";
import { flags, state } from "longshot/game";
import { held, pending } from "longshot/items";
import log from "longshot/log";
import { save } from "longshot/storage";
import { now } from "longshot/time";
import { ALL_TRACKED_ACTORS, DUNGEONS, EXTRA_EQUIPMENT_ACTORS, POLL_TOAST_ACTORS } from "./catalog.ts";
import type { ItemVisual, SeedActorMap } from "./icons.ts";
import {
  ALL_FORGING_ACTORS,
  ALL_SOUL_ACTORS,
  SHUFFLED_DUNGEON_ITEM_ACTORS,
  isUniqueBooleanDungeonDedupKey,
  resolveCanonicalDedupKey,
  stripDerivedForm,
} from "./icons.ts";

export interface BridgeGrantEntry {
  readonly key: string;
  readonly item: string;
  readonly count?: number;
  readonly sender?: string;
  readonly label?: string;
}

export interface BridgeToastEntry {
  readonly key?: string;
  readonly text: string;
  readonly subtitle?: string;
  readonly actor?: string;
  readonly sender?: string;
  readonly seconds?: number;
}

export interface DungeonSummary {
  readonly name: string;
  readonly small_keys: number;
  readonly max_keys: number;
  readonly boss_key: boolean;
  readonly map: boolean;
  readonly compass: boolean;
}

export interface SmithingSummary {
  readonly forged: number;
  readonly total: number;
  readonly materials: number;
  readonly blades?: readonly string[];
}

export interface RadarPoint {
  readonly id: string;
  readonly label: string;
  readonly map?: string | null;
  readonly pos: readonly [number, number, number];
}

export interface BridgeTrackerPayload {
  readonly seed_label?: string;
  readonly in_dialogue?: boolean;
  readonly items?: readonly { readonly item: string; readonly owned: boolean; readonly count?: number }[];
  readonly medallions?: readonly string[];
  readonly stones?: readonly string[];
  readonly dungeons?: readonly DungeonSummary[];
  readonly smithing?: SmithingSummary | null;
  readonly radar?: readonly RadarPoint[];
}

export interface BridgeStatePayload {
  readonly seq?: number;
  readonly toasts_enabled?: boolean;
  readonly toast_placement?: number;
  readonly toast_duration?: number;
  readonly toast_duration_index?: number;
  readonly grants?: readonly BridgeGrantEntry[];
  readonly toasts?: readonly BridgeToastEntry[];
  readonly tracker?: BridgeTrackerPayload | null;
  readonly seed_actors?: SeedActorMap | null;
}

export interface FeedEntry {
  readonly id: number;
  readonly text: string;
  readonly kind: "check" | "grant" | "ap";
}

export interface ActiveToast {
  readonly id: number;
  readonly key: string;
  readonly title: string;
  readonly subtitle?: string;
  readonly visual: ItemVisual;
  readonly createdAtMs: number;
  readonly updatedAtMs: number;
  readonly expiresAtMs: number;
  readonly coalescedTotal?: number;
}

export interface InventoryDelta {
  readonly actor: string;
  readonly rawActor?: string;
  readonly delta: number;
  readonly source: "held" | "flag" | "dungeon" | "check";
}

export type DungeonDelta = InventoryDelta;

export interface CompanionSnapshot {
  readonly revision: number;
  readonly slot: number | null;
  readonly checksCount: number;
  readonly checkedLocations: readonly string[];
  readonly pendingGrants: number;
  readonly bridgeSeq: number;
  readonly seedLabel: string;
  readonly inDialogue: boolean;
  readonly heldCounts: { readonly [actor: string]: number };
  readonly dungeons: readonly DungeonSummary[];
  readonly smithing: SmithingSummary;
  readonly radar: readonly RadarPoint[];
  readonly feed: readonly FeedEntry[];
  readonly activeToasts: readonly ActiveToast[];
  readonly turboActive: boolean;
}

interface KeptState {
  bridgeSeq: number;
  processedGrants: string[];
  seenToasts: string[];
  feedSeq: number;
  feed: FeedEntry[];
  seedLabel: string;
  inDialogue: boolean;
  smithing: SmithingSummary;
  dungeonsOverride: DungeonSummary[] | null;
  radar: RadarPoint[];
  seedActors: SeedActorMap;
}

const DEFAULT_SMITHING: SmithingSummary = { forged: 0, total: 0, materials: 0, blades: [] };
export const MAX_VISIBLE_TOASTS = 3;

const kept = dev.keep<KeptState>("impshot-companion-state", () => ({
  bridgeSeq: 0,
  processedGrants: [],
  seenToasts: [],
  feedSeq: 0,
  feed: [],
  seedLabel: "ImpShot 4.0",
  inDialogue: false,
  smithing: DEFAULT_SMITHING,
  dungeonsOverride: null,
  radar: [],
  seedActors: {},
}));

const processedGrantSet = new Set<string>(kept.processedGrants);
const seenToastSet = new Set<string>(kept.seenToasts);
const checkedSet = new Set<string>();
let heldCounts: { [actor: string]: number } = {};
let flagStates: { [flagName: string]: boolean } = {};
let activeToasts: ActiveToast[] = [];
let toastSeq = 0;
let inventoryBaselineReady = false;
let turboActive = false;
let revision = 1;
let lastInventoryPollAtMs = -1_000_000;
let lastLoadedSlot: number | null | undefined = undefined;
const pendingInventoryDeltas: InventoryDelta[] = [];
const knownPresentFlags = new Set<string>();
const knownAbsentFlags = new Set<string>();
const latchedUniqueToasts = new Set<string>();

export function hasLatchedUniqueToast(key: string): boolean {
  return latchedUniqueToasts.has(key);
}

export function latchUniqueToast(key: string): void {
  if (key) {
    latchedUniqueToasts.add(key);
  }
}

const ALL_TRACKED_ACTORS_SET: ReadonlySet<string> = new Set<string>(ALL_TRACKED_ACTORS);
const HELD_POLL_ACTORS: readonly string[] = Array.from(
  new Set([
    ...ALL_TRACKED_ACTORS,
    ...EXTRA_EQUIPMENT_ACTORS,
    "Item_Arrow_Normal",
    "Item_DekuSeed",
    "Item_DekuStick",
    "Item_DekuNut",
    "Item_Quiver_Small",
    "Item_BulletBag_Small",
  ]),
);
const POLL_TOAST_SET: ReadonlySet<string> = new Set(POLL_TOAST_ACTORS);
const BASE_WATCHED_ACTORS: readonly string[] = Array.from(
  new Set([
    ...POLL_TOAST_ACTORS,
    ...ALL_SOUL_ACTORS,
    ...ALL_FORGING_ACTORS,
    ...SHUFFLED_DUNGEON_ITEM_ACTORS,
  ]),
);
let watchedActors: string[] = [...BASE_WATCHED_ACTORS];
let watchedCheckFlags: { readonly flagName: string; readonly rawActor: string; readonly canonical: string }[] = [];

const RANDO_ONCE_RE = /^(?:Obj|Shop)_RandoOnce_([0-9a-fA-F]+)$/;

function rebuildWatchedActors(seedActors: SeedActorMap): void {
  const combined = new Set<string>(BASE_WATCHED_ACTORS);
  const checks: { readonly flagName: string; readonly rawActor: string; readonly canonical: string }[] = [];
  const seenCheckFlags = new Set<string>();
  for (const [rawKey, entry] of Object.entries(seedActors)) {
    const onceMatch = RANDO_ONCE_RE.exec(rawKey);
    if (onceMatch && entry?.actor) {
      const flagName = `Rando.Check.${onceMatch[1]}`;
      if (!seenCheckFlags.has(flagName)) {
        seenCheckFlags.add(flagName);
        checks.push({
          flagName,
          rawActor: rawKey,
          canonical: stripDerivedForm(entry.actor),
        });
      }
    }
    for (const cand of [rawKey, entry?.actor ?? ""]) {
      const clean = stripDerivedForm(cand);
      if (
        clean &&
        (clean.startsWith("Item_Soul_") ||
          clean.startsWith("Item_Part_") ||
          clean.startsWith("Item_KeyRing_") ||
          clean.startsWith("Item_SmallKey_") ||
          clean.startsWith("Item_BossKey_") ||
          clean.startsWith("Item_Map_") ||
          clean.startsWith("Item_Compass_") ||
          clean.startsWith("Item_Trap_") ||
          clean.startsWith("Item_Medal_") ||
          clean.startsWith("Item_Stone_") ||
          clean.startsWith("Item_Melody_"))
      ) {
        combined.add(clean);
      }
    }
  }
  watchedActors = Array.from(combined);
  watchedCheckFlags = checks;
  knownAbsentFlags.clear();
}

const listeners = new Set<() => void>();

export function emitEvent(payload: Record<string, unknown>): void {
  log.info(`[IMPSHOT_EVENT]${JSON.stringify(payload)}`);
}

let started = false;

function readSlot(): number | null {
  return started && has("storage.save.slot") ? save.slot() : null;
}

function readPending(): number {
  return started && has("items.pending") ? pending() : 0;
}

function buildDungeons(counts: { readonly [actor: string]: number }): DungeonSummary[] {
  if (kept.dungeonsOverride && kept.dungeonsOverride.length > 0) {
    return kept.dungeonsOverride;
  }
  return DUNGEONS.map((d) => ({
    name: d.short,
    small_keys: counts[`Item_Dungeon_SmallKey_${d.dungeonKey}`] ?? 0,
    max_keys: d.maxKeys,
    boss_key: (counts[`Item_Dungeon_BossKey_${d.dungeonKey}`] ?? 0) > 0,
    map: (counts[`Item_Dungeon_Map_${d.dungeonKey}`] ?? 0) > 0,
    compass: (counts[`Item_Dungeon_Compass_${d.dungeonKey}`] ?? 0) > 0,
  }));
}

let currentSnapshot: CompanionSnapshot = makeSnapshot();

function makeSnapshot(): CompanionSnapshot {
  return {
    revision,
    slot: readSlot(),
    checksCount: checkedSet.size,
    checkedLocations: Array.from(checkedSet),
    pendingGrants: readPending(),
    bridgeSeq: kept.bridgeSeq,
    seedLabel: kept.seedLabel,
    inDialogue: kept.inDialogue,
    heldCounts: { ...heldCounts },
    dungeons: buildDungeons(heldCounts),
    smithing: kept.smithing,
    radar: kept.radar,
    feed: [...kept.feed],
    activeToasts: [...activeToasts],
    turboActive,
  };
}

function bump(): void {
  revision += 1;
  currentSnapshot = makeSnapshot();
  for (const fn of listeners) {
    fn();
  }
}

export function subscribeStore(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getSnapshot(): CompanionSnapshot {
  return currentSnapshot;
}

export function getSeedActors(): SeedActorMap {
  return kept.seedActors;
}

export function setSeedActors(map: SeedActorMap): void {
  kept.seedActors = map;
  rebuildWatchedActors(map);
}

export function getActiveToastByKey(key: string): ActiveToast | undefined {
  const present = now();
  return activeToasts.find((t) => t.key === key && t.expiresAtMs > present);
}

export function enqueueToast(opts: {
  readonly key?: string;
  readonly title: string;
  readonly subtitle?: string;
  readonly visual: ItemVisual;
  readonly durationMs?: number;
  readonly coalescedTotal?: number;
}): ActiveToast {
  const present = now();
  const durationMs = Math.max(800, Math.min(12000, Math.trunc(opts.durationMs ?? 3800)));
  const title = opts.title.trim().slice(0, 180);
  const subtitle = opts.subtitle?.trim().slice(0, 180) || undefined;

  activeToasts = activeToasts.filter((t) => t.expiresAtMs > present);

  if (opts.key) {
    const existingIdx = activeToasts.findIndex((t) => t.key === opts.key);
    if (existingIdx >= 0) {
      const prev = activeToasts[existingIdx];
      const updated: ActiveToast = {
        ...prev,
        title,
        subtitle,
        visual: opts.visual,
        updatedAtMs: present,
        expiresAtMs: present + durationMs,
        coalescedTotal: opts.coalescedTotal ?? prev.coalescedTotal,
      };
      activeToasts = [
        ...activeToasts.slice(0, existingIdx),
        updated,
        ...activeToasts.slice(existingIdx + 1),
      ];
      bump();
      return updated;
    }
  }

  toastSeq += 1;
  const entry: ActiveToast = {
    id: toastSeq,
    key: opts.key || `toast:${toastSeq}`,
    title,
    subtitle,
    visual: opts.visual,
    createdAtMs: present,
    updatedAtMs: present,
    expiresAtMs: present + durationMs,
    coalescedTotal: opts.coalescedTotal,
  };
  activeToasts = [...activeToasts, entry].slice(-MAX_VISIBLE_TOASTS);
  bump();
  return entry;
}

export function pruneExpiredToasts(): void {
  if (activeToasts.length === 0) {
    return;
  }
  const present = now();
  const next = activeToasts.filter((t) => t.expiresAtMs > present);
  if (next.length !== activeToasts.length) {
    activeToasts = next;
    bump();
  }
}

export function clearActiveToasts(): void {
  if (activeToasts.length > 0) {
    activeToasts = [];
    bump();
  }
}

export function retimeActiveToasts(durationMs: number): void {
  if (activeToasts.length === 0) {
    return;
  }
  const clamped = Math.max(800, Math.min(12000, Math.trunc(durationMs)));
  const present = now();
  activeToasts = activeToasts
    .map((t) => ({
      ...t,
      expiresAtMs: t.createdAtMs + clamped,
    }))
    .filter((t) => t.expiresAtMs > present);
  bump();
}

export function pushFeed(kind: FeedEntry["kind"], text: string): void {
  kept.feedSeq += 1;
  kept.feed = [{ id: kept.feedSeq, text, kind }, ...kept.feed].slice(0, 40);
  bump();
}

export function loadSaveChecks(): void {
  started = true;
  checkedSet.clear();
  if (has("storage.save.get")) {
    const stored = save.get("checkedLocations");
    if (Array.isArray(stored)) {
      for (const item of stored) {
        if (typeof item === "string") {
          checkedSet.add(item);
        }
      }
    }
  }
  bump();
}

export function recordCheck(location: string): void {
  if (!checkedSet.has(location)) {
    checkedSet.add(location);
    if (has("storage.save.set")) {
      save.set("checkedLocations", Array.from(checkedSet));
    }
  }
  pushFeed("check", `Checked ${location}`);
}

function drainPendingInventoryDeltas(): InventoryDelta[] {
  if (pendingInventoryDeltas.length === 0) {
    return [];
  }
  return pendingInventoryDeltas.splice(0, pendingInventoryDeltas.length);
}

export function refreshInventoryFromGame(opts?: {
  readonly consume?: boolean;
  readonly force?: boolean;
}): InventoryDelta[] {
  const consume = Boolean(opts?.consume);
  const force = Boolean(opts?.force);
  const canReadState = has("game.state");
  if (canReadState) {
    const st = state();
    if (st.mode === "title") {
      inventoryBaselineReady = false;
      flagStates = {};
      knownPresentFlags.clear();
      knownAbsentFlags.clear();
      pendingInventoryDeltas.length = 0;
      latchedUniqueToasts.clear();
      lastLoadedSlot = undefined;
      lastInventoryPollAtMs = -1_000_000;
      clearActiveToasts();
      return [];
    }
    if (st.loading) {
      return [];
    }
  }

  const present = now();
  if (!force && inventoryBaselineReady && present - lastInventoryPollAtMs < 150) {
    return consume ? drainPendingInventoryDeltas() : [];
  }

  const canHeld = has("items.held");
  const canFlagGet = has("game.flags.get");
  const canFlagHas = has("game.flags.has");
  if (!canHeld && !canFlagGet) {
    return consume ? drainPendingInventoryDeltas() : [];
  }

  lastInventoryPollAtMs = present;

  let changed = false;
  let sawAnyHeld = false;
  const deltas: InventoryDelta[] = [];
  const seenPassDedupKeys = new Set<string>();
  const next: { [actor: string]: number } = { ...heldCounts };

  const pushDelta = (
    actor: string,
    delta: number,
    source: InventoryDelta["source"],
    rawActor?: string,
  ): void => {
    if (!actor.startsWith("Item_Trap_") && source !== "check") {
      const dedup = resolveCanonicalDedupKey(actor);
      if (seenPassDedupKeys.has(dedup)) {
        return;
      }
      seenPassDedupKeys.add(dedup);
    } else if (source === "check" && !actor.startsWith("Item_Trap_")) {
      const dedup = resolveCanonicalDedupKey(actor);
      if (seenPassDedupKeys.has(dedup)) {
        return;
      }
      seenPassDedupKeys.add(dedup);
    }
    deltas.push(rawActor ? { actor, rawActor, delta, source } : { actor, delta, source });
  };

  const syncBaselineOrUnlatch = (actor: string, ownedNow: boolean, wasOwned: boolean): void => {
    const dedup = resolveCanonicalDedupKey(actor);
    const isUnique = isUniqueBooleanDungeonDedupKey(dedup) || actor.startsWith("Item_KeyRing_");
    if (!isUnique) {
      return;
    }
    if (!inventoryBaselineReady && ownedNow) {
      latchedUniqueToasts.add(actor.startsWith("Item_KeyRing_") ? actor : dedup);
    } else if (!ownedNow && wasOwned) {
      latchedUniqueToasts.delete(actor.startsWith("Item_KeyRing_") ? actor : dedup);
    }
  };

  const flagExists = (flagName: string): boolean => {
    if (!canFlagHas) {
      return true;
    }
    if (knownPresentFlags.has(flagName)) {
      return true;
    }
    if (knownAbsentFlags.has(flagName)) {
      return false;
    }
    if (flags.has(flagName)) {
      knownPresentFlags.add(flagName);
      return true;
    }
    knownAbsentFlags.add(flagName);
    return false;
  };

  // Only poll items.held() on genuine vanilla pouch/equipment actors — NEVER on custom randomizer
  // actors (Item_Soul_*, Item_Part_*, Item_Map_*, etc.) which items.held() never tracks.
  if (canHeld) {
    for (const actor of HELD_POLL_ACTORS) {
      const count = held(actor);
      if (count !== null) {
        sawAnyHeld = true;
        if (next[actor] !== count) {
          const prev = next[actor] ?? 0;
          if (inventoryBaselineReady && count > prev && POLL_TOAST_SET.has(actor)) {
            pushDelta(actor, count - prev, "held");
          }
          next[actor] = count;
          changed = true;
        }
      }
    }
  }

  // Poll IsGet.* flags BEFORE DungeonInfo (Item_Dungeon_*) so shuffled pouch items
  // (e.g. Item_Map_Deku / Item_KeyRing_ForestTemple) win same-tick deduplication over
  // ActionGuide's derived DungeonInfo flags (Item_Dungeon_Map_DekuTree).
  if (canFlagGet) {
    for (const actor of watchedActors) {
      const flagName = `IsGet.${actor}`;
      if (!flagExists(flagName)) {
        continue;
      }
      const val = flags.get(flagName);
      const isSet = val === true || (typeof val === "number" && val > 0);
      const prevSet = Boolean(flagStates[flagName]);
      syncBaselineOrUnlatch(actor, isSet, prevSet);
      if (isSet !== prevSet) {
        flagStates[flagName] = isSet;
        if (inventoryBaselineReady && isSet && !prevSet) {
          pushDelta(actor, 1, "flag");
        }
        if (isSet && !actor.startsWith("Item_Trap_") && ALL_TRACKED_ACTORS_SET.has(actor) && (next[actor] ?? 0) < 1) {
          next[actor] = 1;
          changed = true;
        }
      }
    }

    // Poll Rando.Check.<hex> flags for Obj_RandoOnce_* / Shop_RandoOnce_* pickups from seed_actors.json
    // so Enemy Souls and full-wallet/full-bag minor rewards (where PouchMgr::add returns false and
    // Longshot's items.granted never fires) still produce a reliable pickup delta.
    for (const entry of watchedCheckFlags) {
      if (!flagExists(entry.flagName)) {
        continue;
      }
      const val = flags.get(entry.flagName);
      const isSet = val === true || (typeof val === "number" && val > 0);
      const prevSet = Boolean(flagStates[entry.flagName]);
      if (isSet !== prevSet) {
        flagStates[entry.flagName] = isSet;
        if (inventoryBaselineReady && isSet && !prevSet) {
          pushDelta(entry.canonical, 1, "check", entry.rawActor);
        }
      }
    }
  }

  if (canHeld) {
    for (const d of DUNGEONS) {
      const keys = [
        `Item_Dungeon_SmallKey_${d.dungeonKey}`,
        `Item_Dungeon_BossKey_${d.dungeonKey}`,
        `Item_Dungeon_Map_${d.dungeonKey}`,
        `Item_Dungeon_Compass_${d.dungeonKey}`,
      ];
      for (const k of keys) {
        const count = held(k);
        if (count !== null) {
          sawAnyHeld = true;
          const prev = next[k] ?? 0;
          syncBaselineOrUnlatch(k, count > 0, prev > 0);
          if (next[k] !== count) {
            if (inventoryBaselineReady && count > prev) {
              pushDelta(k, count - prev, "dungeon");
            }
            next[k] = count;
            changed = true;
          }
        }
      }
    }
  }

  if (!inventoryBaselineReady && (sawAnyHeld || canFlagGet)) {
    inventoryBaselineReady = true;
  }

  if (changed || readPending() !== currentSnapshot.pendingGrants) {
    heldCounts = next;
    bump();
  }

  if (deltas.length > 0) {
    pendingInventoryDeltas.push(...deltas);
  }
  return consume ? drainPendingInventoryDeltas() : deltas;
}

export function setTurboActive(active: boolean): void {
  if (turboActive !== active) {
    turboActive = active;
    bump();
  }
}

export function hasProcessedGrant(key: string): boolean {
  return processedGrantSet.has(key);
}

export function markProcessedGrant(key: string): void {
  if (!processedGrantSet.has(key)) {
    processedGrantSet.add(key);
    kept.processedGrants.push(key);
    if (kept.processedGrants.length > 4096) {
      const removed = kept.processedGrants.shift();
      if (removed) {
        processedGrantSet.delete(removed);
      }
    }
  }
}

export function hasSeenToast(key: string): boolean {
  return seenToastSet.has(key);
}

export function markSeenToast(key: string): void {
  if (!seenToastSet.has(key)) {
    seenToastSet.add(key);
    kept.seenToasts.push(key);
    if (kept.seenToasts.length > 512) {
      const removed = kept.seenToasts.shift();
      if (removed) {
        seenToastSet.delete(removed);
      }
    }
  }
}

export function updateFromBridge(seq: number, tracker: BridgeTrackerPayload | null | undefined): void {
  kept.bridgeSeq = Math.max(kept.bridgeSeq, seq);
  if (tracker) {
    if (typeof tracker.seed_label === "string" && tracker.seed_label.length > 0) {
      kept.seedLabel = tracker.seed_label;
    }
    if (typeof tracker.in_dialogue === "boolean") {
      kept.inDialogue = tracker.in_dialogue;
    }
    if (tracker.smithing) {
      kept.smithing = {
        forged: Math.max(0, Math.trunc(tracker.smithing.forged || 0)),
        total: Math.max(0, Math.trunc(tracker.smithing.total || 0)),
        materials: Math.max(0, Math.trunc(tracker.smithing.materials || 0)),
        blades: Array.isArray(tracker.smithing.blades) ? [...tracker.smithing.blades] : [],
      };
    }
    if (Array.isArray(tracker.dungeons)) {
      kept.dungeonsOverride = [...tracker.dungeons];
    }
    if (Array.isArray(tracker.radar)) {
      kept.radar = [...tracker.radar];
    }
    const merged: { [actor: string]: number } = { ...heldCounts };
    if (Array.isArray(tracker.items)) {
      for (const entry of tracker.items) {
        if (entry && typeof entry.item === "string") {
          merged[entry.item] = entry.owned ? Math.max(1, Math.trunc(entry.count ?? 1)) : 0;
        }
      }
    }
    if (Array.isArray(tracker.stones)) {
      for (const stone of tracker.stones) {
        if (typeof stone === "string") {
          merged[stone] = 1;
        }
      }
    }
    if (Array.isArray(tracker.medallions)) {
      for (const medal of tracker.medallions) {
        if (typeof medal === "string") {
          merged[medal] = 1;
        }
      }
    }
    heldCounts = merged;
  }
  bump();
}

export function notifySlotChanged(slot: number | null): boolean {
  const inActivePlay =
    inventoryBaselineReady &&
    has("game.state") &&
    (() => {
      const st = state();
      return st.mode === "play" && !st.loading;
    })();

  // Under system/save-slots, rotating autosaves triggered by IsAutoSaveAfterGet items (Enemy Souls,
  // Heart Pieces, etc.) create a fresh autosave slot mid-play and fire save.loaded({ slot: null }).
  // Never wipe active toasts or reset flagStates mid-play on those rotating autosave notifications,
  // or on duplicate save.loaded events for the already-loaded slot.
  const isMidPlayAutosaveReset = slot === null && inActivePlay;
  const isDuplicateSameSlot = slot !== null && slot === lastLoadedSlot && inventoryBaselineReady;

  if (!isMidPlayAutosaveReset && !isDuplicateSameSlot) {
    lastLoadedSlot = slot;
    inventoryBaselineReady = false;
    flagStates = {};
    heldCounts = {};
    knownPresentFlags.clear();
    knownAbsentFlags.clear();
    pendingInventoryDeltas.length = 0;
    latchedUniqueToasts.clear();
    lastInventoryPollAtMs = -1_000_000;
    clearActiveToasts();
    loadSaveChecks();
    emitEvent({ type: "slot", slot });
    return true;
  }

  loadSaveChecks();
  emitEvent({ type: "slot", slot });
  return false;
}
