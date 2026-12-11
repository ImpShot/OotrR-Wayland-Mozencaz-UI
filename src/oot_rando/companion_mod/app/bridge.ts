// Slot-bound Archipelago & ImpShot bridge coordinator + universal in-game item toast router over Longshot 4.0.0:
// - Offline & Online: hooks items.granted + DungeonInfo deltas + bridge_state.json + seed_actors.json
// - Deduplicates bundle containers (Obj_Rupee_Green + Obj_RandoOnce_<hex>), bag auto-fills, and AP mailbox grants
// - Renders 32x32 item icons and dynamic Bow-Gate notes when Elemental Arrows are acquired before Fairy Bow.

import { NotFoundError, has } from "longshot";
import files from "longshot/files";
import { flags, state } from "longshot/game";
import { checked, grant, granted } from "longshot/items";
import log from "longshot/log";
import { state as readPlayerState } from "longshot/player";
import settings, { changed } from "longshot/settings";
import { save } from "longshot/storage";
import { every, now } from "longshot/time";
import { POLL_TOAST_ACTORS } from "./catalog.ts";
import type { ItemVisual, SeedActorMap } from "./icons.ts";
import {
  isUniqueBooleanDungeonDedupKey,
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
  hasLatchedUniqueToast,
  hasProcessedGrant,
  hasSeenToast,
  latchUniqueToast,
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
  "Item_Held_Fire",
  "Item_Held_Ice",
  "Item_Held_Light",
]);

const ELEMENTAL_ARROW_NAMES: { readonly [actor: string]: string } = {
  Item_Arrow_Fire: "Fire Arrows",
  Item_Arrow_Ice: "Ice Arrows",
  Item_Arrow_Light: "Light Arrows",
};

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
const BOW_UNLOCK_WINDOW_MS = 2000;
const AP_DEDUPE_WINDOW_MS = 5000;
const DUNGEON_GRANT_SUPPRESS_MS = 2500;
const DELTA_DEDUPE_WINDOW_MS = 2500;
const SEQUENCE_GRACE_MS = 1500;

let reading = false;
let resyncWanted = false;
const suppressNextToastSettingEmit = new Set<string>();
const inFlightGrants = new Set<string>();
let lastDiskSize: number | null = null;
let lastSeedActorsSize: number | null = null;
let lastDiskSeq = 0;

let lastBowAcquiredAtMs = -1_000_000;
let lastTitleExitOrLoadMs = -1_000_000;
let wasOnTitle = false;
const lastBaseGrantByActor = new Map<
  string,
  { amount: number; atMs: number; toastKey: string; coalescedBase: number }
>();
// Non-deleted timestamp of the most recent real minor pickup grant per coalesce family,
// so Rando.Check.<hex> full-wallet / bag-full fallback never overwrites a real grant that just topped off the cap.
const lastRealMinorGrantAtMs = new Map<string, number>();
const pendingBundleCreditByBase = new Map<
  string,
  {
    amount: number;
    atMs: number;
    toastKey: string;
    rawItem: string;
    canonical: string;
    coalescedBase: number;
  }
>();
const suppressAmmoUntilMs = new Map<string, number>();
const recentDungeonGrantAtMs = new Map<string, number>();
const recentGenericDungeonGrantAtMs = new Map<string, number>();
const pendingKeyRingSmallKeySuppress = new Set<string>();
const recentApToastByActor = new Map<string, { key: string; atMs: number }>();
const recentInGameToastByActor = new Map<string, { key: string; title: string; visual: ItemVisual; atMs: number }>();

const RUPEE_DENOMINATIONS: { readonly [actor: string]: { readonly name: string; readonly amount: number } } = {
  Obj_Rupee_Green: { name: "Green Rupee", amount: 1 },
  TBox_Rupee_Green: { name: "Green Rupee", amount: 1 },
  Obj_Rupee_Blue: { name: "Blue Rupee", amount: 5 },
  TBox_Rupee_Blue: { name: "Blue Rupee", amount: 5 },
  Obj_Rupee_Red: { name: "Red Rupee", amount: 20 },
  TBox_Rupee_Red: { name: "Red Rupee", amount: 20 },
  Obj_Rupee_Purple: { name: "Purple Rupee", amount: 50 },
  TBox_Rupee_Purple: { name: "Purple Rupee", amount: 50 },
  Obj_Rupee_Gold: { name: "Gold Rupee", amount: 200 },
  TBox_Rupee_Gold: { name: "Gold Rupee", amount: 200 },
};

function isRupeeActor(canonical: string): boolean {
  return canonical in RUPEE_DENOMINATIONS;
}

function readNumericFlag(name: string): number | null {
  if (!has("game.flags.get")) {
    return null;
  }
  try {
    if (has("game.flags.has") && !flags.has(name)) {
      return null;
    }
    const v = flags.get(name);
    return typeof v === "number" && Number.isFinite(v) ? v : null;
  } catch {
    return null;
  }
}

function currentWalletCapacity(): number {
  const counts = getSnapshot().heldCounts;
  if ((counts["Item_Wallet_Large"] ?? 0) > 0) return 999;
  if ((counts["Item_Wallet_Medium"] ?? 0) > 0) return 500;
  return 200;
}

function isWalletFull(): boolean {
  const p = has("player.state") ? readPlayerState() : null;
  const rupees =
    typeof p?.rupees === "number" && Number.isFinite(p.rupees)
      ? p.rupees
      : (readNumericFlag("PlayerStatus.CurrentRupee") ?? -1);
  if (rupees < 0) {
    return false;
  }
  const ownedCap = currentWalletCapacity();
  const reportedCap =
    typeof p?.maxRupees === "number" && Number.isFinite(p.maxRupees) && p.maxRupees > 0 ? p.maxRupees : 0;
  const maxRupees = reportedCap > 0 && reportedCap < ownedCap ? reportedCap : ownedCap;
  return maxRupees > 0 && rupees >= maxRupees;
}

function showNothingToast(seedActors: SeedActorMap, present: number): void {
  const recent = recentInGameToastByActor.get("Item_Rando_Nothing");
  if (recent && present - recent.atMs <= 1000) {
    return;
  }
  const visual = resolveItemVisual("Item_Rando_Nothing", seedActors);
  const title = "You got nothing!";
  const toastKey = `nothing:${Math.floor(present / 1000)}`;
  showRichToast({
    key: toastKey,
    title,
    subtitle: "Better luck next time.",
    visual,
  });
  recordRecentInGameToast("Item_Rando_Nothing", { key: toastKey, title, visual, atMs: present });
}

function showWalletFullRupeeToast(rawActor: string, canonical: string, seedActors: SeedActorMap): void {
  const denom = RUPEE_DENOMINATIONS[canonical];
  if (!denom) {
    return;
  }
  const visual = resolveItemVisual(rawActor, seedActors);
  showRichToast({
    key: "pickup:rupee",
    title: `${denom.name} (+${denom.amount})`,
    subtitle: "Wallet full",
    visual,
    coalescedTotal: 0,
  });
}

function ownsAnyActor(actors: readonly string[]): boolean {
  const counts = getSnapshot().heldCounts;
  for (const a of actors) {
    if ((counts[a] ?? 0) > 0) {
      return true;
    }
  }
  return false;
}

function currentBagCapacity(small: string, medium: string, large: string, tiers: readonly [number, number, number]): number {
  const counts = getSnapshot().heldCounts;
  if ((counts[large] ?? 0) > 0) return tiers[2];
  if ((counts[medium] ?? 0) > 0) return tiers[1];
  if ((counts[small] ?? 0) > 0) return tiers[0];
  return 0;
}

function isMinorConsumableActor(canonical: string): boolean {
  return (
    canonical === "Obj_Heart" ||
    canonical === "Item_Heart" ||
    canonical === "Shop_Heart" ||
    canonical === "Shop_Heart_Bundle" ||
    canonical === "Obj_MagicJar_Small" ||
    canonical === "Tbox_MagicJar_Small" ||
    canonical === "Shop_MagicJar_Small" ||
    canonical === "Obj_MagicJar_Large" ||
    canonical === "Tbox_MagicJar_Large" ||
    canonical === "Shop_MagicJar_Large" ||
    canonical.startsWith("Item_MagicJar_") ||
    canonical === "Item_Bomb" ||
    canonical === "Obj_Bomb" ||
    canonical.startsWith("Item_BombBundle_") ||
    canonical.startsWith("Shop_BombBundle_") ||
    canonical.startsWith("TBox_Bomb") ||
    canonical === "Item_Bombchu" ||
    canonical === "Obj_Bombchu" ||
    canonical === "Pouch_Bombchu" ||
    canonical.startsWith("Item_BombchuBundle_") ||
    canonical.startsWith("Shop_BombchuBundle_") ||
    canonical === "Item_Arrow_Normal" ||
    canonical.startsWith("TBox_ArrowBundle_") ||
    canonical.startsWith("Obj_ArrowBundle_") ||
    canonical.startsWith("Shop_ArrowBundle_") ||
    canonical === "Item_DekuSeed" ||
    canonical === "Obj_DekuSeed" ||
    canonical === "TBox_DekuSeedBundle" ||
    canonical.startsWith("Obj_DekuSeedBundle_") ||
    canonical.startsWith("Shop_DekuSeedBundle_") ||
    canonical.endsWith("ScrubBusinessSeed") ||
    canonical === "Item_DekuNut" ||
    canonical === "Obj_DekuNut" ||
    canonical === "TBox_DekuNutBundle" ||
    canonical.startsWith("Shop_DekuNutBundle_") ||
    canonical === "Item_DekuStick" ||
    canonical === "Obj_DekuStick" ||
    canonical.startsWith("Item_DekuStickBundle_") ||
    canonical.startsWith("Shop_DekuStick")
  );
}

function minorPickupBlockedReason(canonical: string): string | null {
  const counts = getSnapshot().heldCounts;
  if (
    canonical === "Item_Bomb" ||
    canonical === "Obj_Bomb" ||
    canonical.startsWith("Item_BombBundle_") ||
    canonical.startsWith("Shop_BombBundle_") ||
    canonical.startsWith("TBox_Bomb")
  ) {
    const cap = currentBagCapacity("Item_BombBag_Small", "Item_BombBag_Medium", "Item_BombBag_Large", [20, 30, 40]);
    if (cap <= 0) {
      return "No Bomb Bag";
    }
    if ((counts["Item_Bomb"] ?? 0) >= cap) {
      return "Bag full";
    }
    return null;
  }
  if (
    canonical === "Item_Bombchu" ||
    canonical === "Obj_Bombchu" ||
    canonical === "Pouch_Bombchu" ||
    canonical.startsWith("Item_BombchuBundle_") ||
    canonical.startsWith("Shop_BombchuBundle_")
  ) {
    if (!ownsAnyActor(["Item_BombBag_Small", "Item_BombBag_Medium", "Item_BombBag_Large"])) {
      return "No Bomb Bag";
    }
    if ((counts["Item_Bombchu"] ?? 0) >= 50) {
      return "Bag full";
    }
    return null;
  }
  if (
    canonical === "Item_DekuNut" ||
    canonical === "Obj_DekuNut" ||
    canonical === "TBox_DekuNutBundle" ||
    canonical.startsWith("Shop_DekuNutBundle_")
  ) {
    const cap = currentBagCapacity("Item_NutBag_Small", "Item_NutBag_Medium", "Item_NutBag_Large", [20, 30, 40]);
    if (cap > 0 && (counts["Item_DekuNut"] ?? 0) >= cap) {
      return "Bag full";
    }
    return null;
  }
  if (
    canonical === "Item_DekuStick" ||
    canonical === "Obj_DekuStick" ||
    canonical.startsWith("Item_DekuStickBundle_") ||
    canonical.startsWith("Shop_DekuStick")
  ) {
    const cap = currentBagCapacity("Item_StickBag_Small", "Item_StickBag_Medium", "Item_StickBag_Large", [10, 20, 30]);
    if (cap > 0 && (counts["Item_DekuStick"] ?? 0) >= cap) {
      return "Bag full";
    }
    return null;
  }
  if (
    canonical === "Item_Arrow_Normal" ||
    canonical.startsWith("TBox_ArrowBundle_") ||
    canonical.startsWith("Obj_ArrowBundle_") ||
    canonical.startsWith("Shop_ArrowBundle_")
  ) {
    if (!ownsFairyBow()) {
      return "No Fairy Bow";
    }
    const cap = currentBagCapacity("Item_Quiver_Small", "Item_Quiver_Medium", "Item_Quiver_Large", [30, 40, 50]) || 30;
    if ((counts["Item_Arrow_Normal"] ?? 0) >= cap) {
      return "Bag full";
    }
    return null;
  }
  if (
    canonical === "Item_DekuSeed" ||
    canonical === "Obj_DekuSeed" ||
    canonical === "TBox_DekuSeedBundle" ||
    canonical.startsWith("Obj_DekuSeedBundle_") ||
    canonical.startsWith("Shop_DekuSeedBundle_") ||
    canonical.endsWith("ScrubBusinessSeed")
  ) {
    if (!ownsAnyActor(["Weapon_Range_SlingShot", "Item_Range_SlingShot"])) {
      return "No Fairy Slingshot";
    }
    const cap =
      currentBagCapacity("Item_BulletBag_Small", "Item_BulletBag_Medium", "Item_BulletBag_Large", [30, 40, 50]) || 30;
    if ((counts["Item_DekuSeed"] ?? 0) >= cap) {
      return "Bag full";
    }
    return null;
  }
  if (
    canonical === "Obj_MagicJar_Small" ||
    canonical === "Tbox_MagicJar_Small" ||
    canonical === "Shop_MagicJar_Small" ||
    canonical === "Obj_MagicJar_Large" ||
    canonical === "Tbox_MagicJar_Large" ||
    canonical === "Shop_MagicJar_Large" ||
    canonical.startsWith("Item_MagicJar_")
  ) {
    if (!ownsAnyActor(["Item_FairyBless_MP", "Item_FairyBless_MPDouble"])) {
      return "No Magic Meter";
    }
    const mp = readNumericFlag("PlayerStatus.MP");
    const maxMp = readNumericFlag("PlayerStatus.MPMax");
    if (maxMp !== null) {
      if (maxMp <= 0) {
        return "No Magic Meter";
      }
      if (mp !== null && mp >= maxMp) {
        return "Magic full";
      }
    }
    return null;
  }
  if (canonical === "Obj_Heart" || canonical === "Item_Heart" || canonical === "Shop_Heart" || canonical === "Shop_Heart_Bundle") {
    const p = has("player.state") ? readPlayerState() : null;
    const life =
      typeof p?.life === "number" && Number.isFinite(p.life)
        ? p.life
        : (readNumericFlag("PlayerStatus.Life") ?? 0);
    const maxLife =
      typeof p?.maxLife === "number" && Number.isFinite(p.maxLife)
        ? p.maxLife
        : (readNumericFlag("PlayerStatus.MaxLife") ?? 0);
    if (maxLife > 0 && life >= maxLife) {
      return "Health full";
    }
    return null;
  }
  return null;
}

function showBlockedMinorPickupToast(
  rawActor: string,
  canonical: string,
  reason: string,
  seedActors: SeedActorMap,
  present: number,
): void {
  const dedupKey = resolveCanonicalDedupKey(canonical);
  const recent = recentInGameToastByActor.get(canonical) ?? recentInGameToastByActor.get(dedupKey);
  if (recent && present - recent.atMs <= BUNDLE_DEDUPE_WINDOW_MS) {
    return;
  }
  const group = resolveCoalesceGroup(canonical);
  const title = resolveItemLabel(rawActor, 1, seedActors).replace(/^Remake:\s+/i, "");
  const visual = resolveItemVisual(rawActor, seedActors);
  const key = group ? `pickup:${group.family}` : `blocked:${dedupKey}`;
  showRichToast({
    key,
    title,
    subtitle: reason,
    visual,
    coalescedTotal: 0,
  });
  recordRecentInGameToast(canonical, { key, title, visual, atMs: present });
}

const NON_STACKABLE_POLL_SET: ReadonlySet<string> = new Set(
  POLL_TOAST_ACTORS.filter(
    (a) => a !== "Item_Bottle" && a !== "Item_Token_Gold" && a !== "Obj_Token_Gold" && a !== "Item_MagicBean",
  ),
);

function activeDedupeWindowMs(): number {
  return Math.max(DELTA_DEDUPE_WINDOW_MS, Math.round(currentToastDurationSeconds() * 1000) + 1500);
}

function toastsEnabled(): boolean {
  return Boolean(settings.get("toasts_enabled"));
}

function ownsFairyBow(): boolean {
  const counts = getSnapshot().heldCounts;
  return (counts["Weapon_Range_Bow"] ?? 0) > 0 || (counts["Item_Range_Bow"] ?? 0) > 0;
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

  // If this AP toast is for an Elemental Arrow and Link does not yet own Fairy Bow, include Bow-Gate notice!
  if (canonical && ELEMENTAL_ARROW_NAMES[canonical] && !ownsFairyBow()) {
    const bowNote = "Held — placed in usable inventory once you own the Fairy Bow";
    subtitle = subtitle ? `${subtitle} · ${bowNote}` : bowNote;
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
        seconds: Math.max(seconds, canonical in ELEMENTAL_ARROW_NAMES && !ownsFairyBow() ? Math.max(seconds, 5.2) : seconds),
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
    seconds: canonical && canonical in ELEMENTAL_ARROW_NAMES && !ownsFairyBow() ? Math.max(seconds, 5.2) : seconds,
  });

  if (canonical && key) {
    const dedupKey = resolveCanonicalDedupKey(canonical);
    recentApToastByActor.set(canonical, { key, atMs: present });
    recentApToastByActor.set(dedupKey, { key, atMs: present });
    if (isUniqueBooleanDungeonDedupKey(dedupKey)) {
      latchUniqueToast(dedupKey);
    } else if (canonical.startsWith("Item_KeyRing_")) {
      latchUniqueToast(canonical);
      pendingKeyRingSmallKeySuppress.add(dedupKey);
    }
  }
}

function recordRecentInGameToast(canonical: string, entry: { key: string; title: string; visual: ItemVisual; atMs: number }): void {
  recentInGameToastByActor.set(canonical, entry);
  const dedupKey = resolveCanonicalDedupKey(canonical);
  if (dedupKey !== canonical) {
    recentInGameToastByActor.set(dedupKey, entry);
  }
  if (isUniqueBooleanDungeonDedupKey(dedupKey)) {
    latchUniqueToast(dedupKey);
  } else if (canonical.startsWith("Item_KeyRing_")) {
    latchUniqueToast(canonical);
  }
}

function genericDungeonFamilyOf(canonical: string): "SmallKey" | "BossKey" | "Map" | "Compass" | null {
  if (canonical === "Item_Dungeon_SmallKey") return "SmallKey";
  if (canonical === "Item_Dungeon_BossKey") return "BossKey";
  if (canonical === "Item_Dungeon_Map") return "Map";
  if (canonical === "Item_Dungeon_Compass") return "Compass";
  return null;
}

function dungeonFamilyOf(canonical: string): "SmallKey" | "BossKey" | "Map" | "Compass" | null {
  if (canonical.startsWith("Item_Trap_")) {
    return null;
  }
  if (
    canonical.startsWith("Item_KeyRing_") ||
    canonical.startsWith("Item_SmallKey_") ||
    canonical.startsWith("Item_Dungeon_SmallKey")
  ) {
    return "SmallKey";
  }
  if (canonical.startsWith("Item_BossKey_") || canonical.startsWith("Item_Dungeon_BossKey")) {
    return "BossKey";
  }
  if (canonical.startsWith("Item_Map_") || canonical.startsWith("Item_Dungeon_Map")) {
    return "Map";
  }
  if (canonical.startsWith("Item_Compass_") || canonical.startsWith("Item_Dungeon_Compass")) {
    return "Compass";
  }
  return null;
}

function recordDungeonGrantFamily(canonical: string, present: number): void {
  const genericKind = genericDungeonFamilyOf(canonical);
  if (genericKind) {
    recentGenericDungeonGrantAtMs.set(genericKind, present);
    recentDungeonGrantAtMs.set(genericKind, present);
    return;
  }
  const kind = dungeonFamilyOf(canonical);
  if (kind) {
    recentDungeonGrantAtMs.set(kind, present);
  }
}

function isNonStackableUniqueItem(canonical: string, dedupKey: string): boolean {
  if (canonical.startsWith("Item_Trap_")) {
    return false;
  }
  return (
    isUniqueBooleanDungeonDedupKey(dedupKey) ||
    canonical.startsWith("Item_KeyRing_") ||
    canonical.startsWith("Item_Melody_") ||
    canonical.startsWith("Item_Soul_") ||
    canonical.startsWith("Item_Part_") ||
    canonical.startsWith("Item_Medal_") ||
    canonical.startsWith("Item_Stone_") ||
    NON_STACKABLE_POLL_SET.has(canonical) ||
    NON_STACKABLE_POLL_SET.has(dedupKey)
  );
}

function syncTitleTransition(present: number): boolean {
  if (!has("game.state")) {
    return false;
  }
  const st = state();
  if (st.mode === "title") {
    wasOnTitle = true;
    pendingKeyRingSmallKeySuppress.clear();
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
  const dedupeWindowMs = activeDedupeWindowMs();
  for (const d of deltas) {
    const actor = d.actor.trim();
    const rawActor = (d.rawActor ?? actor).trim();
    if (!actor || SILENT_INTERNAL_ACTORS.has(actor) || actor.startsWith("Item_Prog_")) {
      continue;
    }

    // Rando.Check.<hex> deltas for minor rewards (Rupees / Ammo / Recovery):
    // repeatable_adapter sets Rando.Check.<hex> on spawn for minor rewards, so when Link's wallet
    // is NOT full, items.granted will fire when Link touches the pickup (skip here to avoid double-toast).
    // When Link's wallet IS full, PouchMgr::add returns false and items.granted never fires, so toast here!
    if (d.source === "check") {
      if (actor === "Item_Rando_Nothing") {
        showNothingToast(seedActors, present);
        continue;
      }
      if (isRupeeActor(actor)) {
        if (!isWalletFull()) {
          continue;
        }
        const recentRupeeAt = lastRealMinorGrantAtMs.get("rupee");
        if (recentRupeeAt !== undefined && present - recentRupeeAt <= 1000) {
          continue;
        }
        const recentBase = lastBaseGrantByActor.get("Obj_Rupee_Green");
        if (recentBase && present - recentBase.atMs <= BUNDLE_DEDUPE_WINDOW_MS) {
          continue;
        }
        showWalletFullRupeeToast(rawActor, actor, seedActors);
        continue;
      }
      const minorGroup = resolveCoalesceGroup(actor);
      if (minorGroup !== null || isMinorConsumableActor(actor)) {
        // Non-rupee minor ammo/magic/heart check: when Link lacks the required bag/meter
        // or is already full, PouchMgr::add never fires items.granted — toast clearly here.
        // When NOT blocked (or when a real grant just topped off this family), let items.granted win!
        const recentFamilyAt = minorGroup ? lastRealMinorGrantAtMs.get(minorGroup.family) : undefined;
        if (recentFamilyAt !== undefined && present - recentFamilyAt <= 1000) {
          continue;
        }
        const blocked = minorPickupBlockedReason(actor);
        if (blocked !== null) {
          showBlockedMinorPickupToast(rawActor, actor, blocked, seedActors, present);
        }
        continue;
      }
    }

    const dedupKey = resolveCanonicalDedupKey(actor);
    if (isUniqueBooleanDungeonDedupKey(dedupKey) && hasLatchedUniqueToast(dedupKey)) {
      continue;
    }
    if (actor.startsWith("Item_KeyRing_") && hasLatchedUniqueToast(actor)) {
      continue;
    }
    const recentInGame = recentInGameToastByActor.get(actor) ?? recentInGameToastByActor.get(dedupKey);
    if (recentInGame && present - recentInGame.atMs <= dedupeWindowMs) {
      continue;
    }
    const recentAp = recentApToastByActor.get(actor) ?? recentApToastByActor.get(dedupKey);
    if (recentAp && present - recentAp.atMs <= Math.max(AP_DEDUPE_WINDOW_MS, dedupeWindowMs)) {
      continue;
    }

    if (actor.startsWith("Item_Dungeon_")) {
      if (actor.startsWith("Item_Dungeon_SmallKey_") && pendingKeyRingSmallKeySuppress.delete(dedupKey)) {
        continue;
      }
      const kind = dungeonFamilyOf(actor);
      // Only suppress across dungeons if a generic un-suffixed Item_Dungeon_<Kind> grant just fired on this chest.
      const lastGenericGrant = kind ? recentGenericDungeonGrantAtMs.get(kind) : undefined;
      if (lastGenericGrant !== undefined && present - lastGenericGrant <= DUNGEON_GRANT_SUPPRESS_MS) {
        if (isUniqueBooleanDungeonDedupKey(dedupKey)) {
          latchUniqueToast(dedupKey);
        }
        continue;
      }
      recordDungeonGrantFamily(actor, present);
      const title = resolveItemLabel(actor, d.delta, seedActors);
      const visual = resolveItemVisual(actor, seedActors);
      const key = `grant:${dedupKey}`;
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

    if (actor.startsWith("Item_KeyRing_")) {
      pendingKeyRingSmallKeySuppress.add(dedupKey);
    }
    recordDungeonGrantFamily(actor, present);

    const arrowName = ELEMENTAL_ARROW_NAMES[actor];
    if (arrowName && !ownsFairyBow()) {
      const toastKey = `arrow:${actor}`;
      const visual = resolveItemVisual(actor, seedActors);
      const title = `${arrowName} acquired!`;
      showRichToast({
        key: toastKey,
        title,
        subtitle: "Held — not placed in usable inventory until you own the Fairy Bow",
        visual,
        seconds: Math.max(currentToastDurationSeconds(), 5.2),
      });
      recordRecentInGameToast(actor, { key: toastKey, title, visual, atMs: present });
      continue;
    }

    const label = resolveItemLabel(rawActor, d.delta, seedActors);
    const visual = resolveItemVisual(rawActor, seedActors);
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
  if (e.mod === "impshot/companion" || (e.key && hasProcessedGrant(e.key))) {
    return;
  }

  const seedActors = getSeedActors();
  const unwrapped = unwrapDerivedActor(rawItem, seedActors);
  const canonical = unwrapped.canonical;
  const dedupKey = resolveCanonicalDedupKey(canonical);

  if (SILENT_INTERNAL_ACTORS.has(canonical) || canonical.startsWith("Item_Prog_")) {
    return;
  }

  if (canonical === "Item_Rando_Nothing") {
    showNothingToast(seedActors, present);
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

  const dedupeWindowMs = activeDedupeWindowMs();
  if (isUniqueBooleanDungeonDedupKey(dedupKey) && hasLatchedUniqueToast(dedupKey)) {
    return;
  }
  if (canonical.startsWith("Item_KeyRing_") && hasLatchedUniqueToast(canonical)) {
    return;
  }

  // If generic un-suffixed Item_Dungeon_<Kind> fires right after DungeonInfo already toasted the specific dungeon item, suppress duplicate
  const genericKind = genericDungeonFamilyOf(canonical);
  if (genericKind) {
    const lastSpecific = recentDungeonGrantAtMs.get(genericKind);
    if (lastSpecific !== undefined && present - lastSpecific <= DUNGEON_GRANT_SUPPRESS_MS) {
      return;
    }
  }

  if (canonical.startsWith("Item_KeyRing_")) {
    pendingKeyRingSmallKeySuppress.add(dedupKey);
  }
  recordDungeonGrantFamily(canonical, present);

  // Track bag/bow/slingshot acquisitions to suppress automatic IsItemStockMaxIfGet ammo fill on the same frame
  const autoAmmo = BAG_AUTOFILL_AMMO[canonical];
  if (autoAmmo) {
    suppressAmmoUntilMs.set(autoAmmo, present + BAG_AUTOFILL_WINDOW_MS);
  }
  if (canonical === "Weapon_Range_Bow" || canonical === "Item_Range_Bow") {
    lastBowAcquiredAtMs = present;
  }

  const suppressUntil = suppressAmmoUntilMs.get(canonical);
  if (suppressUntil !== undefined && present <= suppressUntil) {
    return;
  }

  // Deduplicate AP mailbox grants if bridge_state.json already displayed the rich AP toast for this actor
  if (e.reason === "event") {
    const recentAp = recentApToastByActor.get(canonical) ?? recentApToastByActor.get(dedupKey);
    if (recentAp && present - recentAp.atMs <= Math.max(AP_DEDUPE_WINDOW_MS, dedupeWindowMs)) {
      return;
    }
  }

  // Requirement #6: Bow-Gated Elemental Arrows (Fire / Ice / Light) — evaluated before non-stackable dedupe
  // so unlocking held Elemental Arrows right after acquiring Fairy Bow upgrades the bow toast cleanly.
  const arrowName = ELEMENTAL_ARROW_NAMES[canonical];
  if (arrowName) {
    const hasBow = ownsFairyBow();
    if (!hasBow) {
      const toastKey = `arrow:${canonical}`;
      const visual = resolveItemVisual(canonical, seedActors);
      showRichToast({
        key: toastKey,
        title: `${arrowName} acquired!`,
        subtitle: "Held — not placed in usable inventory until you own the Fairy Bow",
        visual,
        seconds: Math.max(currentToastDurationSeconds(), 5.2),
      });
      recordRecentInGameToast(canonical, {
        key: toastKey,
        title: `${arrowName} acquired!`,
        visual,
        atMs: present,
      });
      return;
    }
    if (present - lastBowAcquiredAtMs <= BOW_UNLOCK_WINDOW_MS) {
      // RandoBowGate is unlocking previously held Elemental Arrows right after acquiring Fairy Bow
      showRichToast({
        key: "grant:Weapon_Range_Bow",
        title: resolveItemLabel("Weapon_Range_Bow", 1, seedActors),
        subtitle: `${arrowName} unlocked and added to your Bow inventory!`,
        visual: resolveItemVisual("Weapon_Range_Bow", seedActors),
        seconds: Math.max(currentToastDurationSeconds(), 4.8),
      });
      return;
    }
  }

  // Deduplicate unique/non-stackable items (Maps, Compasses, Boss Keys, Key Rings, Songs, Souls, Parts, Equipment)
  // when Obj_RandoOnce_* pickup, GetPouchContent, or polling already toasted the item within the active toast window.
  if (isNonStackableUniqueItem(canonical, dedupKey)) {
    const recentUnique = recentInGameToastByActor.get(canonical) ?? recentInGameToastByActor.get(dedupKey);
    if (recentUnique && present - recentUnique.atMs <= dedupeWindowMs) {
      return;
    }
  }

  // Same-frame bundle container deduplication + strict-window repeatable pickup coalescing
  if (unwrapped.isBundleContainer && unwrapped.bundleBase && unwrapped.bundleAmount) {
    const baseRec = lastBaseGrantByActor.get(unwrapped.bundleBase);
    if (baseRec && present - baseRec.atMs <= BUNDLE_DEDUPE_WINDOW_MS) {
      // Base BundleActor already fired on this frame and credited the exact (possibly wallet/bag-capped) count.
      // Consume the match so a rapid second pickup cannot dedupe against it, and upgrade the toast in-place
      // with the true container's visual (and wallet-full note if capped) so a capped Gold/Red Rupee never
      // masquerades as a Purple/Blue Rupee!
      lastBaseGrantByActor.delete(unwrapped.bundleBase);
      const expected = unwrapped.bundleAmount * e.count;
      const credited = baseRec.amount;
      const group = resolveCoalesceGroup(canonical);
      if (group) {
        lastRealMinorGrantAtMs.set(group.family, present);
        const total = baseRec.coalescedBase + credited;
        const unit = total === 1 ? group.unitSingular : group.unitPlural;
        const trueVisual = resolveItemVisual(rawItem, seedActors);
        if (credited < expected) {
          const denom = RUPEE_DENOMINATIONS[canonical];
          const subtitle = denom
            ? `${denom.name} (${expected}) · Wallet full`
            : `${resolveItemLabel(rawItem, 1, seedActors)} · Bag full`;
          showRichToast({
            key: baseRec.toastKey,
            title: `+${total} ${unit}`,
            subtitle,
            visual: trueVisual,
            coalescedTotal: total,
          });
        } else if (baseRec.coalescedBase === 0) {
          showRichToast({
            key: baseRec.toastKey,
            title: `+${total} ${unit}`,
            visual: trueVisual,
            coalescedTotal: total,
          });
        }
      }
      return;
    }
    // If the container itself fired when wallet is full or the bag is missing/full,
    // PouchMgr::add suppresses the base-actor grant — show the full/blocked subtitle directly!
    if (isRupeeActor(canonical) && isWalletFull()) {
      showWalletFullRupeeToast(rawItem, canonical, seedActors);
      return;
    }
    const bundleBlocked = minorPickupBlockedReason(canonical) ?? minorPickupBlockedReason(unwrapped.bundleBase);
    if (bundleBlocked !== null) {
      showBlockedMinorPickupToast(rawItem, canonical, bundleBlocked, seedActors, present);
      return;
    }
    const effectiveCount = unwrapped.bundleAmount * e.count;
    const group = resolveCoalesceGroup(canonical);
    if (group) {
      lastRealMinorGrantAtMs.set(group.family, present);
      const key = `pickup:${group.family}`;
      const active = getActiveToastByKey(key);
      const canCoalesce = Boolean(
        active &&
          e.reason !== "event" &&
          (active.coalescedTotal ?? 0) > 0 &&
          present - active.updatedAtMs <= COALESCE_WINDOW_MS,
      );
      const coalescedBase = canCoalesce ? (active?.coalescedTotal ?? 0) : 0;
      const total = coalescedBase + effectiveCount;
      const unit = total === 1 ? group.unitSingular : group.unitPlural;
      const visual = coalescedBase === 0 ? resolveItemVisual(rawItem, seedActors) : group.visualForTotal(total);
      pendingBundleCreditByBase.set(unwrapped.bundleBase, {
        amount: effectiveCount,
        atMs: present,
        toastKey: key,
        rawItem,
        canonical,
        coalescedBase,
      });
      showRichToast({
        key,
        title: `+${total} ${unit}`,
        visual,
        coalescedTotal: total,
      });
      return;
    }
    pendingBundleCreditByBase.set(unwrapped.bundleBase, {
      amount: effectiveCount,
      atMs: present,
      toastKey: `grant:${dedupKey}`,
      rawItem,
      canonical,
      coalescedBase: 0,
    });
  } else {
    const pendingCredit = pendingBundleCreditByBase.get(canonical);
    if (pendingCredit && present - pendingCredit.atMs <= BUNDLE_DEDUPE_WINDOW_MS) {
      pendingBundleCreditByBase.delete(canonical);
      if (e.count < pendingCredit.amount) {
        const group = resolveCoalesceGroup(pendingCredit.canonical);
        if (group) {
          const total = pendingCredit.coalescedBase + e.count;
          const unit = total === 1 ? group.unitSingular : group.unitPlural;
          const denom = RUPEE_DENOMINATIONS[pendingCredit.canonical];
          const subtitle = denom
            ? `${denom.name} (${pendingCredit.amount}) · Wallet full`
            : `${resolveItemLabel(pendingCredit.rawItem, 1, seedActors)} · Bag full`;
          showRichToast({
            key: pendingCredit.toastKey,
            title: `+${total} ${unit}`,
            subtitle,
            visual: resolveItemVisual(pendingCredit.rawItem, seedActors),
            coalescedTotal: total,
          });
        }
      }
      return;
    }
  }

  const group = resolveCoalesceGroup(canonical);
  if (group) {
    lastRealMinorGrantAtMs.set(group.family, present);
    const key = `pickup:${group.family}`;
    const active = getActiveToastByKey(key);
    const canCoalesce = Boolean(
      active &&
        e.reason !== "event" &&
        (active.coalescedTotal ?? 0) > 0 &&
        present - active.updatedAtMs <= COALESCE_WINDOW_MS,
    );
    const coalescedBase = canCoalesce ? (active?.coalescedTotal ?? 0) : 0;
    const total = coalescedBase + e.count;
    const unit = total === 1 ? group.unitSingular : group.unitPlural;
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
      lastBaseGrantByActor.set(canonical, { amount: e.count, atMs: present, toastKey: key, coalescedBase });
    }
    showRichToast({
      key,
      title: `+${total} ${unit}`,
      visual: group.visualForTotal(total),
      coalescedTotal: total,
    });
    return;
  }

  const label = resolveItemLabel(rawItem, e.count, seedActors).replace(/^Remake:\s+/i, "");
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
      if (!key || key.length > 200 || !item || hasProcessedGrant(key) || inFlightGrants.has(key)) {
        continue;
      }
      inFlightGrants.add(key);
      const count = Math.min(999, Math.max(1, Math.trunc(entry.count ?? 1)));
      try {
        const result = await grant(item, { count, key });
        if (result === "given" || result === "already") {
          markProcessedGrant(key);
        }
        const slot = getSnapshot().slot;
        emitEvent({ type: "grant_ack", key, item, count, result, slot });
        if (result === "given") {
          refreshInventoryFromGame({ force: true });
          const seedActors = getSeedActors();
          const canonical = unwrapDerivedActor(item, seedActors).canonical;
          const itemLabel = entry.label?.trim() || resolveItemLabel(item, count, seedActors);
          const fromText = entry.sender ? `from ${entry.sender}` : undefined;
          let subtitle = fromText;
          let seconds = currentToastDurationSeconds();
          if (canonical in ELEMENTAL_ARROW_NAMES && !ownsFairyBow()) {
            const bowNote = "Held — not placed in usable inventory until you own the Fairy Bow";
            subtitle = subtitle ? `${subtitle} · ${bowNote}` : bowNote;
            seconds = Math.max(seconds, 5.2);
          }
          pushFeed("ap", `Received ${itemLabel}${entry.sender ? ` from ${entry.sender}` : ""}`);
          showRichToast({
            key: `ap:${key}`,
            title: `Received ${itemLabel}`,
            subtitle,
            visual: resolveItemVisual(item, seedActors),
            seconds,
          });
          const dedupKey = resolveCanonicalDedupKey(canonical);
          recentApToastByActor.set(canonical, { key: `ap:${key}`, atMs: now() });
          recentApToastByActor.set(dedupKey, { key: `ap:${key}`, atMs: now() });
          if (isUniqueBooleanDungeonDedupKey(dedupKey)) {
            latchUniqueToast(dedupKey);
          } else if (canonical.startsWith("Item_KeyRing_")) {
            latchUniqueToast(canonical);
            pendingKeyRingSmallKeySuppress.add(dedupKey);
          }
        }
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        log.warn(`bridge grant failed for ${item} (${key}): ${message}`);
        emitEvent({ type: "grant_ack", key, item, count, result: "error", error: message, slot: getSnapshot().slot });
      } finally {
        inFlightGrants.delete(key);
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
        const seqSetting = Number(settings.get("impshot_bridge_seq") ?? 0);
        lastDiskSeq = Math.max(lastDiskSeq, seq, Number.isFinite(seqSetting) ? seqSetting : 0);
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
      const didReset = notifySlotChanged(slot);
      if (didReset) {
        lastTitleExitOrLoadMs = now();
        pendingKeyRingSmallKeySuppress.clear();
        refreshInventoryFromGame({ force: true });
      } else {
        const deltas = refreshInventoryFromGame({ consume: true });
        handleInventoryDeltas(deltas);
      }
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

      // If seed_actors.json maps this chest/placement location (e.g. "GerudoValley_Child/<hex>" or "<hex>"),
      // toast full-wallet rupees, Ice Traps, no-bag/no-magic minor items, Enemy Souls, and Forging Parts
      // when PouchMgr::add suppresses items.granted (or when an opening/ladder cutscene races the grant).
      if (toastsEnabled() && !syncTitleTransition(now())) {
        const seedActors = getSeedActors();
        const slashIdx = e.location.lastIndexOf("/");
        const shortHash = slashIdx >= 0 ? e.location.slice(slashIdx + 1) : e.location;
        const lowerHash = shortHash.toLowerCase();
        const bareHex = lowerHash.startsWith("0x") ? lowerHash.slice(2) : lowerHash;
        const paddedHex = /^[0-9a-f]{1,16}$/.test(bareHex) ? bareHex.padStart(16, "0") : bareHex;
        const mapped =
          seedActors[e.location] ??
          seedActors[shortHash] ??
          seedActors[lowerHash] ??
          seedActors[bareHex] ??
          seedActors[paddedHex];
        if (mapped?.actor) {
          const unwrapped = unwrapDerivedActor(mapped.actor, seedActors);
          const canonical = unwrapped.canonical;
          const present = now();
          if (canonical === "Item_Rando_Nothing") {
            showNothingToast(seedActors, present);
          } else if (isRupeeActor(canonical) && isWalletFull()) {
            const recentBase = lastBaseGrantByActor.get("Obj_Rupee_Green");
            if (!recentBase || present - recentBase.atMs > BUNDLE_DEDUPE_WINDOW_MS) {
              showWalletFullRupeeToast(mapped.actor, canonical, seedActors);
            }
          } else if (canonical.startsWith("Item_Trap_")) {
            const recentTrap = recentInGameToastByActor.get(canonical);
            if (!recentTrap || present - recentTrap.atMs > 1000) {
              const title = resolveItemLabel(mapped.actor, 1, seedActors);
              const visual = resolveItemVisual(mapped.actor, seedActors);
              const toastKey = `trap:${canonical}:${Math.floor(present / 1000)}`;
              showRichToast({ key: toastKey, title, subtitle: "Fake item trap", visual });
              recordRecentInGameToast(canonical, { key: toastKey, title, visual, atMs: present });
            }
          } else if (canonical.startsWith("Item_Soul_") || canonical.startsWith("Item_Part_")) {
            const dedupKey = resolveCanonicalDedupKey(canonical);
            const recent = recentInGameToastByActor.get(canonical) ?? recentInGameToastByActor.get(dedupKey);
            if (!recent || present - recent.atMs > activeDedupeWindowMs()) {
              const title = resolveItemLabel(mapped.actor, 1, seedActors);
              const visual = resolveItemVisual(mapped.actor, seedActors);
              const toastKey = `grant:${dedupKey}`;
              showRichToast({ key: toastKey, title, visual });
              recordRecentInGameToast(canonical, { key: toastKey, title, visual, atMs: present });
            }
          } else {
            const blocked = minorPickupBlockedReason(canonical);
            if (blocked !== null) {
              showBlockedMinorPickupToast(mapped.actor, canonical, blocked, seedActors, present);
            }
          }
        }
      }
    });
  }

  if (has("items.granted")) {
    granted.on((e) => {
      const deltas = refreshInventoryFromGame({ consume: true, force: true });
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
    if (id === "impshot_bridge_seq") {
      void syncSeedActorsFile();
      void syncBridgeFile();
    } else if (id === "impshot_bridge_inline") {
      const text = String(settings.get("impshot_bridge_inline") ?? "").trim();
      if (text) {
        try {
          void applyBridgeState(JSON.parse(text));
        } catch (err) {
          log.warn(`invalid impshot_bridge_inline JSON: ${err instanceof Error ? err.message : String(err)}`);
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
    const deltas = refreshInventoryFromGame({ consume: true });
    handleInventoryDeltas(deltas);

    const seedSizeNow = files.size(SEED_ACTORS_PATH);
    if (seedSizeNow !== null && seedSizeNow !== lastSeedActorsSize) {
      void syncSeedActorsFile();
    }

    const sizeNow = files.size(BRIDGE_PATH);
    const seqSetting = Number(settings.get("impshot_bridge_seq") ?? 0);
    if ((sizeNow !== null && sizeNow !== lastDiskSize) || seqSetting > lastDiskSeq) {
      void syncBridgeFile();
    }
  });

  emitEvent({ type: "ready", version: "0.2.0", slot: getSnapshot().slot });
  void syncSeedActorsFile();
  void syncBridgeFile();
}
