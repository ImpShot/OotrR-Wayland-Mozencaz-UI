import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest
from collections import Counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt import game_overlay_qt
from oot_rando.tracker import game_overlay
from oot_rando.tracker.auto_tracker import (
    count_starting_bottles,
    is_bottle_item_or_actor,
    resolve_bottle_count,
)


class TestBottleSyncAndMultiMonitor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_key_abbr_capitalization_standardized(self):
        for dungeon, abbr in game_overlay.KEY_ABBR.items():
            self.assertEqual(abbr, abbr.upper(), f"{dungeon} abbr should be uppercase")

    def test_starting_and_collected_bottles_exclude_shop_refills(self):
        mf_list = {
            "starting": [
                {"item": "Bottle", "actor": "Item_Bottle"},
                {"item": "Bottle", "actor": "Item_Bottle"},
                {"item": "Bottle", "actor": "Item_Bottle"},
                {"item": "Zeldas Letter", "actor": "Item_ZeldaLetter"},
            ]
        }
        mf_dict = {"starting": {"Bottle": 3, "Kokiri Sword": 1}}
        self.assertEqual(count_starting_bottles(mf_list), 3)
        self.assertEqual(count_starting_bottles(mf_dict), 3)
        self.assertFalse(is_bottle_item_or_actor("Buy Bottle Bug", "Shop_Bottle_Bug"))
        self.assertFalse(is_bottle_item_or_actor("Remake: Shop_Bottle_HalfMilk", "Shop_Bottle_HalfMilk"))
        self.assertTrue(is_bottle_item_or_actor("Bottle with Red Potion", "Item_Bottle_RedPotion"))
        self.assertTrue(is_bottle_item_or_actor("Rutos Letter", "Obj_Bottle_Letter"))
        self.assertTrue(is_bottle_item_or_actor("Bottle", "Shop_Rando_Item_Bottle"))

        snap = {"bool": {}, "enum": {}, "strings": {}}
        counts = Counter({"Bottle": 1})
        self.assertEqual(resolve_bottle_count(snap, counts, Counter(), starting_bottles=3, collected_bottles=0), 3)
        self.assertEqual(resolve_bottle_count(snap, counts, Counter(), starting_bottles=3, collected_bottles=1), 4)
        snap_d = {"bool": {}, "enum": {0xBC32CE24: 3042895075}, "strings": {}}
        self.assertEqual(resolve_bottle_count(snap_d, counts, Counter(), starting_bottles=3, collected_bottles=0), 4)

    def test_overlay_model_and_two_line_songs_keys_canvas(self):
        import hashlib
        from unittest import mock
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QPainter

        canvas = game_overlay_qt._HudCanvas()
        sample_keys = [
            ("Forest Temple", (0, 5), False),
            ("Fire Temple", (2, 8), True),
            ("Water Temple", (6, 6), True),
            ("Shadow Temple", (0, 5), False),
            ("Spirit Temple", (0, 5), False),
            ("Bottom of the Well", (0, 3), None),
            ("Gerudo Training Ground", (0, 9), None),
            ("Ganon's Castle", (0, 2), False),
        ]

        # Probe whether the current Qt offscreen platform renders distinct digit glyphs
        # (Windows offscreen can emit identical fallback tofu boxes for every character).
        def _probe_glyph(ch: str) -> bytes:
            im = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
            im.fill(0)
            pp = QPainter(im)
            pp.setPen(QColor("#ffffff"))
            pp.drawText(im.rect(), Qt.AlignmentFlag.AlignCenter, ch)
            pp.end()
            return bytes(im.constBits())

        offscreen_has_fonts = _probe_glyph("1") != _probe_glyph("3")

        drawn_texts = {}
        render_digests = {}
        for n in (0, 1, 3, 4, 5):
            model = game_overlay.overlay_model({"Bottle": n} if n else {}, {"Bottle"}, {"Bottle"}, [], {}, sample_keys)
            self.assertEqual(model.get("bottle_count"), n)
            bottle_cell = next(c for row in model["cells"] for c in row if c.get("item") == "Bottle")
            self.assertEqual(bottle_cell.get("level"), n)
            self.assertEqual(bottle_cell.get("levels"), 5)
            self.assertEqual(bottle_cell.get("state"), "owned" if n else "missing")

            canvas.set_data(model, 1.2, canvas.search_dirs)
            img = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(0)
            captured = []

            class _SpyPainter(QPainter):
                def drawText(self, *args, **kwargs):
                    if args and isinstance(args[-1], str):
                        captured.append(args[-1])
                    return super().drawText(*args, **kwargs)

            with mock.patch.object(game_overlay_qt, "QPainter", _SpyPainter):
                canvas.render(img)
            drawn_texts[n] = captured
            render_digests[n] = hashlib.sha256(bytes(img.constBits())).hexdigest()

        self.assertNotEqual(render_digests[0], render_digests[1])
        for n in (1, 3, 4, 5):
            self.assertIn(str(n), drawn_texts[n])
        if offscreen_has_fonts:
            self.assertNotEqual(render_digests[1], render_digests[3])
            self.assertNotEqual(render_digests[3], render_digests[4])
            self.assertNotEqual(render_digests[4], render_digests[5])

    def test_multimonitor_clamping_and_single_monitor_button(self):
        hud = game_overlay_qt.QtGameHud(None, None)
        self.assertFalse(hasattr(hud, "screen_btn"))
        self.assertTrue(hasattr(hud, "mon_btn"))
        hud.scale_factor = 1.6
        hud.update_model(game_overlay.overlay_model({"Bottle": 4}, {"Bottle"}, {"Bottle"}, [], {}))

        class _FakeScreen:
            def __init__(self, x, y, w, h):
                self._rect = QRect(x, y, w, h)
            def availableGeometry(self):
                return self._rect
            def geometry(self):
                return self._rect

        w, h = hud._effective_hud_size()
        for ox, oy, sw, sh in (
            (0, 0, 1366, 768),
            (0, 0, 1920, 1080),
            (278, 0, 2048, 1152),
            (0, 1152, 2560, 1440),
            (2560, 0, 3840, 2160),
            (0, 0, 1080, 1920),
        ):
            scr = _FakeScreen(ox, oy, sw, sh)
            cx, cy = hud._clamp_local_pos(2009, 939, scr, pad=16)
            self.assertGreaterEqual(cx, 0)
            self.assertGreaterEqual(cy, 0)
            self.assertLessEqual(cx + w, sw)
            self.assertLessEqual(cy + h, sh)
            bx, by = hud._pos_from_norm(1.0, 1.0, scr, pad=16)
            self.assertLessEqual(bx + w, sw)
            self.assertLessEqual(by + h, sh)
        hud.close()


if __name__ == "__main__":
    unittest.main()



class TestSaveWorkSlotTieBreaker(unittest.TestCase):
    def test_save_work_identical_mtime_prefers_newer_sibling_save_slot(self):
        import tempfile
        from pathlib import Path
        from oot_rando.gui.party_save_card import _select_party_save

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            uid = "5a3c9e1f0b7d24680000000000000001"
            s0 = root / "save" / uid / "slot_00" / "progress.sav"
            s4 = root / "save" / uid / "slot_04" / "progress.sav"
            w0 = root / "save-work" / uid / "slot_00" / "progress.sav"
            w4 = root / "save-work" / uid / "slot_04" / "progress.sav"
            for p in (s0, s4, w0, w4):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"SAV")
            os.utime(s0, (1_700_000_100, 1_700_000_100))
            os.utime(s4, (1_700_000_500, 1_700_000_500))
            os.utime(w0, (1_700_001_000, 1_700_001_000))
            os.utime(w4, (1_700_001_000, 1_700_001_000))

            picked, _, _ = _select_party_save(root / "save")
            self.assertEqual(picked.parent.name, "slot_04")
