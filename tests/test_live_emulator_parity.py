import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_src_path = str(Path(__file__).resolve().parents[1] / "src")
if _src_path not in sys.path:
    sys.path.insert(0, _src_path)

from oot_rando.patching.randomize_kokiri import BUILD, TITLE  # noqa: E402
from oot_rando.randomizer.randomizer_core import (  # noqa: E402
    ADAPTER_VERSION,
    GENERATOR_VERSION,
    Settings,
    settings_identity,
)
from oot_rando.tracker import live_memory  # noqa: E402
from oot_rando.tracker.auto_tracker import (  # noqa: E402
    HEART_PIECE_INT_HASH,
    POUCH_BOTTLE_INT_HASHES,
    RUPEE_INT_HASH,
    TrackerSession,
)


def _u32(val: int) -> bytes:
    return (int(val) & 0xFFFFFFFF).to_bytes(4, "little")


def _s32(val: int) -> bytes:
    return int(val).to_bytes(4, "little", signed=True)


def _u64(val: int) -> bytes:
    return (int(val) & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little")


def _put32(buf: bytearray, off: int, val: int) -> None:
    buf[off : off + 4] = _u32(val)


def _put64(buf: bytearray, off: int, val: int) -> None:
    buf[off : off + 8] = _u64(val)


def _pack_bool_tables(bool_map):
    items = list(bool_map.items())
    count = len(items)
    size = max(16, count * 2)
    table = bytearray(size * 8)
    entries = bytearray(count * 24)
    zero4 = bytes(4)
    for idx, (h_key, val) in enumerate(items):
        slot = h_key % size
        while table[slot * 8 : slot * 8 + 4] != zero4:
            slot = (slot + 1) % size
        table[slot * 8 : slot * 8 + 8] = _u32(h_key) + _u32(idx)
        entries[idx * 24 + 22] = 1 if val else 0
    return bytes(table), size, bytes(entries), count


def _pack_scalar_tables(val_map, entry_size, val_offset, signed):
    items = list(val_map.items())
    count = len(items)
    size = max(16, count * 2)
    table = bytearray(size * 8)
    entries = bytearray(count * entry_size)
    zero4 = bytes(4)
    for idx, (h_key, val) in enumerate(items):
        slot = h_key % size
        while table[slot * 8 : slot * 8 + 4] != zero4:
            slot = (slot + 1) % size
        table[slot * 8 : slot * 8 + 8] = _u32(h_key) + _u32(idx)
        off = idx * entry_size + val_offset
        entries[off : off + 4] = _s32(val) if signed else _u32(val)
    return bytes(table), size, bytes(entries), count


def _make_seed(base: Path, marker: int) -> Path:
    root = base / "seed"
    (root / "romfs").mkdir(parents=True)
    (root / "romfs" / "resource").write_bytes(b"unchanged")
    settings = Settings("emu-parity-test")
    ident = settings_identity(settings)
    checks = [{"id": "chest", "name": "Chest", "region": "Kokiri"}]
    metadata = {
        "schema_version": 1,
        "seed_id": ident,
        "seed_marker": str(marker),
        "inventory": [],
        "known_bool64": ["10"],
        "checks": {
            "chest": {
                "collection": {"type": "bool64", "hash": "10"},
                "reward": "Hookshot",
                "item": "Progressive Hookshot",
                "logic": "exact",
                "location": "Remake|chest",
            }
        },
    }
    tracking = json.dumps(metadata).encode("utf-8")
    (root / "tracking.json").write_bytes(tracking)
    manifest = {
        "schema_version": 1,
        "title_id": TITLE,
        "build_id": BUILD,
        "generator_version": GENERATOR_VERSION,
        "adapter_version": ADAPTER_VERSION,
        "seed_id": ident,
        "settings": settings.to_dict(),
        "files": {
            "resource": {
                "size": 9,
                "sha256": hashlib.sha256(b"unchanged").hexdigest(),
            }
        },
        "tracking": {"sha256": hashlib.sha256(tracking).hexdigest()},
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "checks.json").write_text(
        json.dumps({"seed_id": ident, "checks": checks}), encoding="utf-8"
    )
    return root


class _FakeEmulatorHostMemory:
    def __init__(
        self,
        host_module=0x240000000,
        guest_code=0x80000000,
        seed_marker=0x12345678,
        overflow_int=False,
    ):
        self.host_module = host_module
        self.guest_code = guest_code
        self.host_base = host_module - guest_code
        self.chunks = {}
        self.base = 0
        self.slot = 0
        self.overflow_int = overflow_int

        offset = live_memory.GAMEDATA_SLOT - live_memory.HOOKSHOT_MAIN
        self.guest_slot = guest_code + offset
        holder = 0x88001000
        manager = 0x88002000

        bool_tbl, bool_sz, bool_ent, bool_cnt = _pack_bool_tables({
            live_memory.SEQUENCE_IS_CHILDHOOD: True,
            seed_marker: True,
        })
        int_tbl, int_sz, int_ent, int_cnt = _pack_scalar_tables(
            {
                RUPEE_INT_HASH: 245,
                HEART_PIECE_INT_HASH: 3,
                POUCH_BOTTLE_INT_HASHES[0]: 1,
                POUCH_BOTTLE_INT_HASHES[1]: 1,
            },
            live_memory.INT_ENTRY_SIZE,
            live_memory.INT_VAL_OFFSET,
            signed=True,
        )
        enum_tbl, enum_sz, enum_ent, enum_cnt = _pack_scalar_tables(
            {live_memory.ENUM_PROBE: 583476108},
            live_memory.ENUM_ENTRY_SIZE,
            live_memory.ENUM_VAL_OFFSET,
            signed=False,
        )

        self._put_guest(self.guest_slot, _u64(holder))
        self._put_guest(holder, _u64(manager))

        mgr_buf = bytearray(0xD00)
        b_tbl_addr, b_ent_addr = 0x89000000, 0x89010000
        i_tbl_addr, i_ent_addr = 0x89020000, 0x89030000
        e_tbl_addr, e_ent_addr = 0x89040000, 0x89050000

        _put32(mgr_buf, 16, bool_cnt)
        _put64(mgr_buf, 24, b_ent_addr)
        _put64(mgr_buf, 32, b_tbl_addr)
        _put32(mgr_buf, 44, bool_sz)

        im = live_memory.INT_MGR_OFFSET
        _put32(mgr_buf, im + 0x08, int_cnt)
        _put64(mgr_buf, im + 0x10, i_ent_addr)
        _put64(mgr_buf, im + 0x18, i_tbl_addr)
        _put32(mgr_buf, im + 0x24, int_sz)

        em = live_memory.ENUM_MGR_OFFSET
        _put32(mgr_buf, em + 0x08, enum_cnt)
        _put64(mgr_buf, em + 0x10, e_ent_addr)
        _put64(mgr_buf, em + 0x18, e_tbl_addr)
        _put32(mgr_buf, em + 0x24, enum_sz)

        self._put_guest(manager, bytes(mgr_buf))
        self._put_guest(b_tbl_addr, bool_tbl)
        self._put_guest(b_ent_addr, bool_ent)
        self._put_guest(i_tbl_addr, int_tbl)
        self._put_guest(i_ent_addr, int_ent)
        self._put_guest(e_tbl_addr, enum_tbl)
        self._put_guest(e_ent_addr, enum_ent)
        self.int_table_guest = i_tbl_addr

        self.regions = [
            (self.host_module, 0x06000000, live_memory.MEM_COMMIT),
            (self.host_base + 0x88000000, 0x02000000, live_memory.MEM_COMMIT),
        ]

    def _put_guest(self, guest_addr, data):
        self.chunks[self.host_base + guest_addr] = bytes(data)

    def read_host(self, host_addr, size):
        for start, buf in self.chunks.items():
            end = start + len(buf)
            if start <= host_addr and host_addr + size <= end:
                off = host_addr - start
                return buf[off : off + size]
        if any(r0 <= host_addr and host_addr + size <= r0 + rsz for r0, rsz, _ in self.regions):
            return bytes(size)
        return None

    def attach(self):
        self.base = self.host_base
        self.slot = self.guest_slot

    def read(self, guest, size):
        if self.overflow_int and guest == self.int_table_guest:
            raise OverflowError("transitional guest pointer")
        raw = self.read_host(self.base + guest, size)
        if raw is None:
            raise live_memory.LiveUnavailable(f"cannot read at {guest:#x}")
        return raw

    def close(self):
        pass


class LiveEmulatorParityTests(unittest.TestCase):
    def test_emulator_relocated_slot_reads_bool_int_and_enum_tables(self):
        mem = _FakeEmulatorHostMemory(seed_marker=0x22334455)
        live = live_memory.LiveGameData(memory=mem)
        snap = live.snapshot()
        self.assertTrue(snap["bool"].get(0x22334455))
        self.assertEqual(snap["int"][RUPEE_INT_HASH], 245)
        self.assertEqual(snap["int"][HEART_PIECE_INT_HASH], 3)
        self.assertEqual(snap["enum"][live_memory.ENUM_PROBE], 583476108)

        mem_ovf = _FakeEmulatorHostMemory(seed_marker=0x22334455, overflow_int=True)
        snap_ovf = live_memory.LiveGameData(memory=mem_ovf).snapshot()
        self.assertTrue(snap_ovf["bool"].get(0x22334455))
        self.assertIn("int_status", snap_ovf)
        self.assertEqual(snap_ovf["enum"][live_memory.ENUM_PROBE], 583476108)

    def test_tracker_session_tracks_emulator_with_none_or_missing_save_path(self):
        marker = 0x33445566
        mem = _FakeEmulatorHostMemory(seed_marker=marker)
        live = live_memory.LiveGameData(memory=mem)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            seed = _make_seed(base, marker)
            manual_dir = base / "manual"
            sess = TrackerSession(
                seed, "My game", save_path=None, live=live, manual_directory=manual_dir
            )
            self.assertEqual(sess.save_path, "")
            summary = sess.refresh()
            self.assertTrue(sess.live_connected)
            self.assertIn("Real time (game memory)", summary["status"])
            inv, _known, _tracked = sess.inventory()
            self.assertEqual(inv.get("Rupees"), 245)
            self.assertEqual(inv.get("Bottle"), 2)
            self.assertEqual(inv.get("Heart Pieces"), 3)

            missing_sav = str(base / "missing" / "progress.sav")
            sess_missing = TrackerSession(
                seed, "My game", save_path=missing_sav, live=live, manual_directory=manual_dir
            )
            summary2 = sess_missing.refresh()
            self.assertTrue(sess_missing.live_connected)
            self.assertIn("Real time (game memory)", summary2["status"])

    def test_overlay_and_kwin_detect_emulators_and_extra_emulators(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from oot_rando.gui_qt import game_overlay_qt
        from oot_rando.gui_qt.theme_qt import FontsQt

        _app = QApplication.instance() or QApplication([])
        try:
            live_memory.set_extra_emulators("ryujinx, customemu.exe")
            tokens = game_overlay_qt._kwin_game_tokens()
            expected = ("hookshot", "longshot", "eden", "yuzu", "citron", "sudachi", "ryujinx", "customemu")
            for name in expected:
                self.assertIn(name, tokens)

            fake_win = types.SimpleNamespace(
                user32=types.SimpleNamespace(
                    IsWindowVisible=lambda _h: True,
                    EnumWindows=lambda cb, lp: cb(101, lp),
                ),
                enum_proc=lambda fn: fn,
                pid=lambda _h: 777,
                exe=lambda _p: "C:/Emulators/Eden/eden.exe",
                client_rect=lambda _h: (0, 0, 1280, 720),
            )
            self.assertTrue(game_overlay_qt._win32_emulator_window_open(fake_win, live_memory.emulator_exes()))
            fake_win.exe = lambda _p: "C:/Windows/notepad.exe"
            self.assertFalse(game_overlay_qt._win32_emulator_window_open(fake_win, live_memory.emulator_exes()))

            with tempfile.TemporaryDirectory() as tmp:
                state = types.SimpleNamespace(
                    tracker=None,
                    hud_show_songs=True,
                    hud_show_keys=True,
                    hud_bg_opacity=0,
                )
                hud = game_overlay_qt.QtGameHud(state, FontsQt(), position_file=Path(tmp) / "pos.json")
                try:
                    with (
                        mock.patch.object(game_overlay_qt.sys, "platform", "linux"),
                        mock.patch.object(live_memory, "linux_game_port_pids", return_value=[]),
                        mock.patch.object(live_memory, "linux_emulator_pids", return_value=[4242]) as emu_mock,
                    ):
                        self.assertTrue(hud._game_running_now())
                        emu_mock.assert_called_once()

                    state.tracker = types.SimpleNamespace(live_connected=True)
                    self.assertTrue(hud._game_running_now())
                finally:
                    hud.close()
        finally:
            live_memory.set_extra_emulators("")



    def test_no_game_window_keeps_hud_hidden_and_no_setpixelcolor_or_thread_qt(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QApplication
        from oot_rando import pc_port
        from oot_rando.gui_qt import game_overlay_qt, party_save_card_qt
        from oot_rando.gui_qt.theme_qt import FontsQt

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port_dir = base / "Longshot"
            (port_dir / "romfs").mkdir(parents=True)
            (port_dir / "image.bin").write_bytes(b"img")
            self.assertFalse(pc_port.is_port_process(str(port_dir / "OoT-Randomizer")))
            self.assertFalse(pc_port.is_port_process(str(port_dir / "Longshot-Launcher")))
            self.assertTrue(pc_port.is_port_process(str(port_dir / "longshot")))

            state = types.SimpleNamespace(
                tracker=None,
                hud_show_songs=True,
                hud_show_keys=True,
                hud_bg_opacity=0,
            )
            hud = game_overlay_qt.QtGameHud(state, FontsQt(), position_file=base / "pos.json")
            try:
                self.assertTrue(hud.auto_follow_game)
                with mock.patch.object(hud, "_game_running_now", return_value=False):
                    self.assertTrue(hud.toggle())
                    self.assertFalse(hud.isVisible())
                    self.assertIn("game not found", hud.status)
            finally:
                hud.close()

            icon_dir = base / "icons"
            icon_dir.mkdir()
            icon_file = icon_dir / "Song_Lullaby.png"
            src_img = QImage(24, 24, QImage.Format.Format_RGBA8888)
            src_img.fill(QColor(216, 196, 72, 255))
            self.assertTrue(src_img.save(str(icon_file)))
            pm_hud = game_overlay_qt._resolve_hud_icon("Song_Lullaby", [icon_dir], 18, False, ghost_unowned=True)
            pm_card = party_save_card_qt._load_qt_icon(icon_file, 18, False, ghost_unowned=True)
            self.assertFalse(pm_hud.isNull())
            self.assertFalse(pm_card.isNull())

        src_root = Path(__file__).resolve().parents[1] / "src"
        for py_file in src_root.rglob("*.py"):
            txt = py_file.read_text(encoding="utf-8")
            self.assertNotIn("setPixelColor", txt, f"setPixelColor found in {py_file}")
        turbo_txt = (src_root / "oot_rando" / "tracker" / "turbo_a.py").read_text(encoding="utf-8")
        self.assertNotIn("QApplication", turbo_txt)

if __name__ == "__main__":
    unittest.main()
