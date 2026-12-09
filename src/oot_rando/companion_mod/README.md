# ImpShot Companion (`impshot/companion`)

Native **Longshot 4.0.0** (`api = "0.1"`, `runtime = "js"`) TypeScript/TSX companion mod for **ImpShot-Launcher** and **OotrR / Midna's Devotion**.

## Features
- **In-Game Vulkan HUD (`ui.hud`)**: Compact theme-aware status card showing seed/slot, Spiritual Stones & Medallions (`<Icon item="..." />` directly from the player's RomFS), completed checks, Smithing progress, and pending Archipelago grants.
- **Detachable OS Pop-Out Tracker `<Window>` (`ui.window`, `#3175`)**: Tabbed tracker (`Items & Quest`, `Dungeons`, `Smithing & AP`, `Settings`) that can be popped out via its title bar into a standalone SDL3 (Wayland/X11) or Win32 window for multi-monitor fullscreen play.
- **Pause Menu Integration (`ui.pausemenu`)**: Adds an `ImpShot Tracker` button to the in-game Pause Menu System page alongside the `F6` keybind.
- **Slot-Bound Crash-Safe Archipelago Bridge (`items.read`, `items.grant`, `storage`)**: Coordinates with ImpShot's Python `ArchipelagoClient` (`ws://` & `wss://`) over stock Longshot 4.0.0 `HOS_CONTROL` (`option_set` `impshot_bridge_seq` + `src/bridge_state.json`, which sits in `src/` while `entry = "app/main.tsx"` so `mod_watch_hash` never triggers script reloads) and streams `[IMPSHOT_EVENT]` JSON lines over `HOS_CONTROL` `subscribe(events:["log"])`. Respects Spec 12.5 taint rules with zero `net:*` or unsafe permissions.
- **Zero-Privilege Native Turbo-A (`input.read`, `input.write`)**: Supports dedicated key/chord (`T` / `ZL+ZR`), cutscene/dialogue hold-A mashing, and hold-A everywhere without `/dev/uinput` or mutating `settings.toml` `pad_a`.
- **Optional 3D Check Radar (`gfx.world`)**: Projects `<World>` 3D labels over nearby unchecked coordinates in the current map.
