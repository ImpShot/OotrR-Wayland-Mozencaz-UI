import _src_path  # noqa: F401
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oot_rando import pc_port
from oot_rando.tracker import game_overlay, live_memory


class DualExecutableHooksTest(unittest.TestCase):
    def test_port_exe_and_game_folder_support_legacy_stable_and_split_nightly_layouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            # 1. ImpShot Stable v3.2.0 managed version:
            #    versions/<id>/Longshot.exe (or Longshot.x86_64) + builds/default/longshot (wrapper) + builds/default/bin/longshot[.exe]
            stable_ver = base / "stable-v320"
            stable_build = stable_ver / "builds" / "default"
            (stable_build / "bin").mkdir(parents=True)
            (stable_ver / "version.json").write_text('{"channel": "stable"}', encoding="utf-8")
            (stable_ver / "longshot.exe").touch()
            (stable_ver / "longshot.x86_64").touch()
            (stable_build / "image.bin").touch()
            (stable_build / "romfs").mkdir()
            (stable_build / "longshot").touch()  # Linux wrapper script at build root
            (stable_build / "bin" / "longshot").touch()

            self.assertTrue(pc_port.is_port_folder(stable_ver))
            self.assertTrue(pc_port.is_port_folder(stable_build))
            self.assertEqual(pc_port.port_exe(stable_ver), stable_build / "bin" / "longshot")
            self.assertEqual(pc_port.port_exe(stable_build), stable_build / "bin" / "longshot")
            self.assertEqual(pc_port.game_folder(str(stable_build / "bin" / "longshot")), stable_build)
            self.assertTrue(pc_port.is_port_process(str(stable_build / "bin" / "longshot")))

            # 2. ImpShot Split Nightly/PR managed version (Linux & Windows):
            #    versions/<id>/longshot.exe + builds/default/longshot-game.exe + data/image.bin
            split_ver = base / "nightly-split"
            split_build = split_ver / "builds" / "default"
            (split_build / "data").mkdir(parents=True)
            (split_ver / "version.json").write_text('{"channel": "nightly"}', encoding="utf-8")
            (split_ver / "longshot.exe").touch()
            (split_ver / "longshot.x86_64").touch()
            (split_build / "data" / "image.bin").touch()
            (split_build / "longshot-game.exe").touch()

            self.assertTrue(pc_port.is_port_folder(split_ver))
            self.assertTrue(pc_port.is_port_folder(split_build))
            self.assertEqual(pc_port.port_exe(split_ver), split_build / "longshot-game.exe")
            self.assertEqual(pc_port.port_exe(split_build), split_build / "longshot-game.exe")
            self.assertEqual(pc_port.game_folder(str(split_build / "longshot-game.exe")), split_build)
            self.assertTrue(pc_port.is_port_process(str(split_build / "longshot-game.exe")))

    def test_linux_game_port_pids_hooks_both_legacy_bin_longshot_and_split_longshot_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp) / "proc"
            proc.mkdir()
            links = {}

            def readlink(path):
                try:
                    return links[Path(path)]
                except KeyError:
                    raise FileNotFoundError(path) from None

            def add_proc(pid: int, comm: str, exe_target: str, has_guest_memfd: bool) -> None:
                pdir = proc / str(pid)
                (pdir / "fd").mkdir(parents=True)
                (pdir / "comm").write_text(comm + "\n", encoding="utf-8")
                links[pdir / "exe"] = exe_target
                if has_guest_memfd:
                    fd = pdir / "fd" / "7"
                    fd.touch()
                    links[fd] = "/memfd:longshot-guest (deleted)"
                (pdir / "maps").write_text("", encoding="utf-8")

            # Split supervisor (no guest memfd) vs split game child (has guest memfd) vs legacy v3.2.0 bin/longshot (has guest memfd)
            add_proc(4100, "Longshot.x86_64", "/games/versions/split/Longshot.x86_64", False)
            add_proc(4101, "longshot-game", "/games/versions/split/builds/default/longshot-game", True)
            add_proc(5200, "longshot", "/games/versions/v320/builds/default/bin/longshot", True)

            # Linux /proc uses symbolic links but its behavior can be
            # exercised without elevation or Windows Developer Mode.
            with mock.patch.object(live_memory.os, "readlink", side_effect=readlink):
                all_port = live_memory.linux_port_pids(proc=str(proc), own=999999)
                game_only = live_memory.linux_game_port_pids(proc=str(proc), own=999999)
            self.assertEqual(all_port, [4100, 4101, 5200])
            self.assertEqual(game_only, [4101, 5200])

    def test_kwin_find_game_window_handles_both_setups_and_ignores_shader_prep(self):
        try:
            from oot_rando.gui_qt import game_overlay_qt as goq
        except ImportError:
            self.skipTest("PySide6 not installed")

        tracker = object.__new__(goq._KWinWaylandTracker)
        # Split setup: supervisor shader/builder window + actual longshot-game window
        tracker.windows = {
            "prep": {
                "pid": 4100,
                "x": 100,
                "y": 100,
                "w": 640,
                "h": 360,
                "caption": "Longshot — Preparing shaders",
                "cls": "longshot",
                "active": False,
            },
            "split_game": {
                "pid": 4101,
                "x": 200,
                "y": 120,
                "w": 1280,
                "h": 720,
                "caption": "Longshot",
                "cls": "longshot-game",
                "active": True,
            },
        }
        with mock.patch.dict(os.environ, {"IMPSHOT_LAUNCHER_PID": "3000"}, clear=False):
            hit = tracker.find_game_window({4101})
            self.assertIsNotNone(hit)
            self.assertEqual(hit[0], "split_game")

            # Before longshot-game opens, shader prep alone must NOT be mistaken for the game window
            tracker.windows = {"prep": tracker.windows["prep"]}
            self.assertIsNone(tracker.find_game_window(set()))

            # Original Stable v3.2.0 single-executable setup (bin/longshot)
            tracker.windows = {
                "legacy_game": {
                    "pid": 5200,
                    "x": 260,
                    "y": 90,
                    "w": 1280,
                    "h": 720,
                    "caption": "The Legend of Zelda: Ocarina of Time",
                    "cls": "longshot",
                    "active": True,
                }
            }
            hit_legacy = tracker.find_game_window({5200})
            self.assertIsNotNone(hit_legacy)
            self.assertEqual(hit_legacy[0], "legacy_game")

    def test_win32_find_game_prefers_split_game_exe_and_supports_legacy_longshot_exe(self):
        win = object.__new__(game_overlay._Win32)

        class FakeWT:
            @staticmethod
            def HWND(v):
                return v

        win.wt = FakeWT
        win.enum_proc = lambda fn: fn

        windows = []

        class FakeUser32:
            @staticmethod
            def IsWindowVisible(_hwnd):
                return True

            @staticmethod
            def EnumWindows(cb, _lparam):
                for hwnd, _pid, _exe, _title, _rect in windows:
                    cb(hwnd, 0)

        win.user32 = FakeUser32
        win.pid = lambda hwnd: next(w[1] for w in windows if w[0] == hwnd)
        win.exe = lambda pid: next(w[2] for w in windows if w[1] == pid)
        win._title = lambda hwnd: next(w[3] for w in windows if w[0] == hwnd)
        win.client_rect = lambda hwnd: next(w[4] for w in windows if w[0] == hwnd)

        # Split setup: supervisor Longshot.exe + child longshot-game.exe -> picks longshot-game.exe
        windows[:] = [
            (101, 4100, "C:/ImpShot/versions/abc/Longshot.exe", "Longshot", (0, 0, 1600, 900)),
            (102, 4101, "C:/ImpShot/versions/abc/builds/default/longshot-game.exe", "Longshot", (0, 0, 1280, 720)),
        ]
        self.assertEqual(win.find_game(), (102, 4101))

        # Shader prep window alone -> ignored
        windows[:] = [
            (101, 4100, "C:/ImpShot/versions/abc/Longshot.exe", "Longshot — Preparing shaders", (0, 0, 640, 360)),
        ]
        self.assertEqual(win.find_game(), (None, None))

        # Original Stable v3.2.0 setup: builds/default/bin/longshot.exe -> matched cleanly
        windows[:] = [
            (201, 5200, "C:/ImpShot/versions/v320/builds/default/bin/longshot.exe", "Longshot", (0, 0, 1280, 720)),
        ]
        self.assertEqual(win.find_game(), (201, 5200))


if __name__ == "__main__":
    unittest.main()
