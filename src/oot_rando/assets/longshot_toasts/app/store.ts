// Reactive companion state store + HOS_CONTROL [OOTR_EVENT] emitter + per-save persistence + active HUD toast queue.

import { has } from "longshot";
import dev from "longshot/dev";
import { flags, state } from "longshot/game";
import { held, pending } from "longshot/items";
import log from "longshot/log";
import { save } from "longshot/storage";
import { now } from "longshot/time";
import { ALL_TRACKED_ACTORS, DUNGEONS, POLL_TOAST_ACTORS } from "./catalog.ts";
import type { ItemVisual, SeedActorMap } from "./icons.ts";
import { ALL_SOUL_ACTORS, stripDerivedForm } from "./icons.ts";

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
  readonly expiresAtMs: number;
  readonly coalescedTotal?: number;
}

export interface InventoryDelta {
  readonly actor: string;
  readonly delta: number;
  readonly source: "held" | "flag" | "dungeon";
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
  dungeonsOverride: DungeonSummary[] | null;
  radar: RadarPoint[];
  seedActors: SeedActorMap;
}

export const MAX_VISIBLE_TOASTS = 3;

const kept = dev.keep<KeptState>("ootr-toasts-state", () => ({
  bridgeSeq: 0,
  processedGrants: [],
  seenToasts: [],
  feedSeq: 0,
  feed: [],
  seedLabel: "OoTR",
  inDialogue: false,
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

const BASE_WATCHED_ACTORS: readonly string[] = Array.from(
  new Set([...POLL_TOAST_ACTORS, ...ALL_SOUL_ACTORS]),
);
let watchedActors: string[] = [...BASE_WATCHED_ACTORS];

function rebuildWatchedActors(seedActors: SeedActorMap): void {
  const combined = new Set<string>(BASE_WATCHED_ACTORS);
  for (const [rawKey, entry] of Object.entries(seedActors)) {
    for (const cand of [rawKey, entry?.actor ?? ""]) {
      const clean = stripDerivedForm(cand);
      if (
        clean &&
        (clean.startsWith("Item_Soul_") ||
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
}

const listeners = new Set<() => void>();

export function emitEvent(payload: Record<string, unknown>): void {
  log.info(`[OOTR_EVENT]${JSON.stringify(payload)}`);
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

export function refreshInventoryFromGame(): InventoryDelta[] {
  const canReadState = has("game.state");
  if (canReadState) {
    const st = state();
    if (st.mode === "title") {
      inventoryBaselineReady = false;
      flagStates = {};
      clearActiveToasts();
      return [];
    }
    if (st.loading) {
      return [];
    }
  }

  const canHeld = has("items.held");
  const canFlagGet = has("game.flags.get");
  const canFlagHas = has("game.flags.has");
  if (!canHeld && !canFlagGet) {
    return [];
  }

  let changed = false;
  let sawAnyHeld = false;
  const deltas: InventoryDelta[] = [];
  const next: { [actor: string]: number } = { ...heldCounts };
  const trackedSet = new Set<string>(ALL_TRACKED_ACTORS);

  if (canHeld) {
    for (const actor of ALL_TRACKED_ACTORS) {
      const count = held(actor);
      if (count !== null) {
        sawAnyHeld = true;
        if (next[actor] !== count) {
          const prev = next[actor] ?? 0;
          if (inventoryBaselineReady && count > prev && POLL_TOAST_ACTORS.includes(actor)) {
            deltas.push({ actor, delta: count - prev, source: "held" });
          }
          next[actor] = count;
          changed = true;
        }
      }
    }

    for (const actor of watchedActors) {
      if (trackedSet.has(actor) || actor.startsWith("Item_Trap_")) {
        continue;
      }
      const count = held(actor);
      if (count !== null) {
        sawAnyHeld = true;
        if (next[actor] !== count) {
          const prev = next[actor] ?? 0;
          if (inventoryBaselineReady && count > prev) {
            deltas.push({ actor, delta: count - prev, source: "held" });
          }
          next[actor] = count;
          changed = true;
        }
      }
    }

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
          if (next[k] !== count) {
            const prev = next[k] ?? 0;
            if (inventoryBaselineReady && count > prev) {
              deltas.push({ actor: k, delta: count - prev, source: "dungeon" });
            }
            next[k] = count;
            changed = true;
          }
        }
      }
    }
  }

  if (canFlagGet) {
    for (const actor of watchedActors) {
      const flagName = `IsGet.${actor}`;
      if (canFlagHas && !flags.has(flagName)) {
        continue;
      }
      const val = flags.get(flagName);
      const isSet = val === true || (typeof val === "number" && val > 0);
      const prevSet = Boolean(flagStates[flagName]);
      if (isSet !== prevSet) {
        flagStates[flagName] = isSet;
        if (inventoryBaselineReady && isSet && !prevSet) {
          deltas.push({ actor, delta: 1, source: "flag" });
        }
        if (isSet && !actor.startsWith("Item_Trap_") && trackedSet.has(actor) && (next[actor] ?? 0) < 1) {
          next[actor] = 1;
          changed = true;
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
  return deltas;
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

export function notifySlotChanged(slot: number | null): void {
  inventoryBaselineReady = false;
  flagStates = {};
  heldCounts = {};
  clearActiveToasts();
  loadSaveChecks();
  emitEvent({ type: "slot", slot });
}
