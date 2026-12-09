// Headless positioned Item-Icon Toast Overlay for Longshot 4.0.0.
// All HUD cards, tracker windows, radar, and Turbo-A live in ImpShot's own custom Qt overlay.

import settings, { changed } from "longshot/settings";
import type { HudRegion, Mounted } from "longshot/ui";
import {
  Box,
  Icon,
  Image,
  Text,
  mount,
  styles,
  useSetting,
  useSyncExternalStore,
} from "longshot/ui";
import type { ItemVisual } from "./icons.ts";
import type { ActiveToast } from "./store.ts";
import { clearActiveToasts, getSnapshot, subscribeStore } from "./store.ts";

export interface ToastPlacementSpec {
  readonly region: HudRegion;
  readonly anchor: "start" | "center" | "end";
  readonly alignItems: "flexStart" | "center" | "flexEnd";
}

export const TOAST_PLACEMENTS: readonly ToastPlacementSpec[] = [
  { region: "top-right", anchor: "end", alignItems: "flexEnd" },
  { region: "top", anchor: "center", alignItems: "center" },
  { region: "top-left", anchor: "start", alignItems: "flexStart" },
  { region: "bottom-right", anchor: "end", alignItems: "flexEnd" },
  { region: "bottom", anchor: "center", alignItems: "center" },
  { region: "bottom-left", anchor: "start", alignItems: "flexStart" },
];

export function resolveToastPlacement(rawIndex: unknown): ToastPlacementSpec {
  const idx = typeof rawIndex === "number" && Number.isFinite(rawIndex) ? Math.trunc(rawIndex) : 0;
  return TOAST_PLACEMENTS[Math.max(0, Math.min(TOAST_PLACEMENTS.length - 1, idx))] ?? TOAST_PLACEMENTS[0];
}

const s = styles({
  toastStackEnd: {
    flexDirection: "column",
    alignItems: "flexEnd",
    gap: 8,
  },
  toastStackCenter: {
    flexDirection: "column",
    alignItems: "center",
    gap: 8,
  },
  toastStackStart: {
    flexDirection: "column",
    alignItems: "flexStart",
    gap: 8,
  },
  toastCard: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    padding: { left: 12, right: 14, top: 8, bottom: 8 },
    background: "$cardCompact",
    borderRadius: "$radius.card",
    border: 1,
    borderColor: "$accent",
    minSize: { width: 220 },
    maxSize: { width: 420 },
  },
  toastIconBox: {
    size: { width: 32, height: 32 },
    alignItems: "center",
    justifyContent: "center",
  },
  toastIcon: {
    size: { width: 32, height: 32 },
    fontSize: 28,
  },
  toastTextCol: {
    flexDirection: "column",
    gap: 2,
    flexShrink: 1,
  },
  toastTitle: {
    fontSize: "$text.body",
    fontWeight: "bold",
    color: "$inkBright",
    fontVariantNumeric: "tabular",
  },
  toastSubtitle: {
    fontSize: "$text.small",
    color: "$muted",
  },
});

function VisualIcon({ visual, style }: { visual: ItemVisual; style: Record<string, unknown> }) {
  if (visual.kind === "bntx") {
    return <Icon item={visual.item} style={style} />;
  }
  if (visual.kind === "image") {
    return <Image src={visual.src} fit="contain" style={style} />;
  }
  return <Icon name={visual.name} tint={visual.tint} style={style} />;
}

function ToastCard({ toast }: { toast: ActiveToast }) {
  return (
    <Box style={s.toastCard}>
      <Box style={s.toastIconBox}>
        <VisualIcon visual={toast.visual} style={s.toastIcon} />
      </Box>
      <Box style={s.toastTextCol}>
        <Text style={s.toastTitle} maxLines={1}>
          {toast.title}
        </Text>
        {toast.subtitle ? (
          <Text style={s.toastSubtitle} maxLines={2}>
            {toast.subtitle}
          </Text>
        ) : null}
      </Box>
    </Box>
  );
}

function ToastOverlay() {
  const [toastsOn] = useSetting("toasts_enabled");
  const [placementIdx] = useSetting("toast_placement");
  useSetting("toast_duration");
  const snap = useSyncExternalStore(subscribeStore, getSnapshot);
  if (!toastsOn || snap.activeToasts.length === 0) {
    return null;
  }
  const placement = resolveToastPlacement(placementIdx);
  const stackStyle =
    placement.alignItems === "center"
      ? s.toastStackCenter
      : placement.alignItems === "flexStart"
        ? s.toastStackStart
        : s.toastStackEnd;
  return (
    <Box style={stackStyle}>
      {snap.activeToasts.map((toast) => (
        <ToastCard key={toast.id} toast={toast} />
      ))}
    </Box>
  );
}

let toastOverlayHandle: Mounted | null = null;
let mountedToastPlacementKey = "";

function mountOrRemountToastOverlay(): void {
  const placement = resolveToastPlacement(settings.get("toast_placement"));
  const nextKey = `${placement.region}:${placement.anchor}`;
  if (toastOverlayHandle && toastOverlayHandle.isMounted && mountedToastPlacementKey === nextKey) {
    return;
  }
  if (toastOverlayHandle && toastOverlayHandle.isMounted) {
    toastOverlayHandle.unmount();
  }
  mountedToastPlacementKey = nextKey;
  toastOverlayHandle = mount(<ToastOverlay />, {
    surface: "hud",
    id: `item-toasts-${placement.region}`,
    title: "ImpShot Item Toasts",
    region: placement.region,
    anchor: placement.anchor,
    margin: 28,
    hideWithGame: false,
  });
}

export function startUi(): void {
  mountOrRemountToastOverlay();

  changed.on(({ id }) => {
    if (id === "toast_placement") {
      mountOrRemountToastOverlay();
    } else if (id === "toasts_enabled" && !settings.get("toasts_enabled")) {
      clearActiveToasts();
    }
  });
}
