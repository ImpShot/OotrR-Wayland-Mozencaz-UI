from pathlib import Path as _BootPath
import sys as _boot_sys
for _boot_dir in (_BootPath(__file__).resolve().parent, _BootPath(__file__).resolve().parents[1] / "src"):
    if str(_boot_dir) not in _boot_sys.path:
        _boot_sys.path.insert(0, str(_boot_dir))
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt.main_window import RandomizerWindow, _QolInstallThread
from oot_rando.gui_qt.new_seed_page_qt import NewSeedPageQt
from oot_rando.gui_qt.setup_page import SetupPage
from oot_rando.gui_qt.state import QtAppState
from oot_rando.logic import rando_options
from oot_rando.randomizer.qol_install import QolInstall
from oot_rando.randomizer.randomizer_core import Settings


class QtShellParityBatch1BTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_new_seed_apply_settings_preserves_starting_items_and_toggles(self):
        with tempfile.TemporaryDirectory() as tmp:
            st_dir = Path(tmp) / "state"
            with mock.patch("oot_rando.gui_qt.state.STATE", st_dir):
                state = QtAppState()
                page = NewSeedPageQt(state)
                full = dict(rando_options.preset("ap_defaults"))
                full["start_inventory_from_pool"] = {"Progressive Hookshot": 2}
                s = Settings(
                    seed="zelda-parity-seed",
                    open_forest=False,
                    skip_locked_cutscenes=False,
                    skip_auto_dialogues=True,
                    skip_chest_cutscenes=False,
                    skulltulas_always_present=True,
                    full=full,
                )
                page.apply_settings(s)
                rebuilt = page.build_settings()
                self.assertEqual(rebuilt.seed, "zelda-parity-seed")
                self.assertFalse(rebuilt.open_forest)
                self.assertTrue(rebuilt.skulltulas_always_present)
                self.assertFalse(rebuilt.skip_locked_cutscenes)
                self.assertFalse(rebuilt.skip_chest_cutscenes)
                self.assertEqual(rebuilt.full.get("start_inventory_from_pool"), {"Progressive Hookshot": 2})
                preview_lbl = page._option_widgets["start_inventory_from_pool"][1]
                self.assertNotEqual(preview_lbl.text(), "None")

    def test_one_manual_skip_toggle_drives_both_generator_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("oot_rando.gui_qt.state.STATE", Path(tmp) / "state"):
                page = NewSeedPageQt(QtAppState())
                self.assertNotIn("skip_locked_cutscenes", page._skip_cbs)
                self.assertNotIn("skip_auto_dialogues", page._skip_cbs)
                manual = page._skip_cbs["manual_skip"]
                for on in (False, True):
                    manual.setChecked(on)
                    built = page.build_settings()
                    self.assertEqual((built.skip_locked_cutscenes, built.skip_auto_dialogues), (on, on))
                # A seed whose two skips differ keeps its exact pair until the user flips the toggle.
                page.apply_settings(Settings(seed="mixed", skip_locked_cutscenes=True, skip_auto_dialogues=False))
                self.assertFalse(manual.isChecked())
                built = page.build_settings()
                self.assertEqual((built.skip_locked_cutscenes, built.skip_auto_dialogues), (True, False))
                manual.setChecked(True)
                built = page.build_settings()
                self.assertEqual((built.skip_locked_cutscenes, built.skip_auto_dialogues), (True, True))

    def test_setup_page_qol_callback_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            st_dir = Path(tmp) / "state"
            with mock.patch("oot_rando.gui_qt.state.STATE", st_dir):
                state = QtAppState()
                called = []
                page = SetupPage(
                    state,
                    on_install_qol=lambda intro, chests, toasts: called.append((intro, chests, toasts)),
                )
                page.qol_intro_cb.setChecked(False)
                page.qol_chests_cb.setChecked(True)
                page.qol_toasts_cb.setChecked(False)
                page._handle_qol_click()
                self.assertEqual(called, [(False, True, False)])
                saved = QtAppState.read_app_state()
                self.assertFalse(saved.get("qol_intro_skip", True))
                self.assertTrue(saved.get("qol_fast_chests", False))
                self.assertFalse(saved.get("qol_in_game_toasts", True))

    def test_qol_worker_runs_install_qol(self):
        with tempfile.TemporaryDirectory() as tmp:
            nup = Path(tmp) / "game.nup"
            mods = Path(tmp) / "mods"
            nup.write_bytes(b"nup")
            mods.mkdir()
            fake_res = QolInstall(mods / "OoT_QoL", ["Test warning"])
            with mock.patch("oot_rando.randomizer.qol_install.install_qol", return_value=fake_res) as m_qol:
                worker = _QolInstallThread(nup, mods, True, False)
                got = []
                worker.finished_ok.connect(got.append)
                worker.run()
                m_qol.assert_called_once()
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0].folder, mods / "OoT_QoL")

    def test_midna_tab_schedules_onboarding_and_wires_jump_to_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st_dir = root / "state"
            cfg_file = root / "midna_cfg" / "settings.json"
            with (
                mock.patch("oot_rando.gui_qt.state.STATE", st_dir),
                mock.patch("oot_rando.gui_qt.main_window.RandomizerWindow._start_turbo"),
                mock.patch("oot_rando.gui_qt.main_window.RandomizerWindow._restore_last_artifact"),
                mock.patch("oot_rando.midnas_devotion.core.config.default_config_dir", return_value=str(cfg_file.parent)),
            ):
                win = RandomizerWindow()
                try:
                    with mock.patch("oot_rando.midnas_devotion.ui.main_window.MainWindow.schedule_startup_onboarding") as m_sched:
                        win.show_page("midnas_devotion")
                        self.assertIsNotNone(win._midna_window)
                        m_sched.assert_called_once()
                        self.assertTrue(callable(getattr(win._midna_window, "_on_jump_to_setup", None)))
                        win._midna_window._on_jump_to_setup()
                        self.assertEqual(win.sidebar.current, "setup")
                finally:
                    win.close()

    def test_reconcile_longshot_multi_channel_picker_updates_mods(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st_dir = root / "state"
            ls_root = root / "Longshot"
            for chan, ver in (("stable", "v3.1.0"), ("rc", "v3.2.0-rc1")):
                p = ls_root / chan / ver
                (p / "romfs" / "Pack").mkdir(parents=True)
                (p / "mods").mkdir(parents=True)
                (p / "image.bin").write_bytes(b"img")
            with (
                mock.patch("oot_rando.gui_qt.state.STATE", st_dir),
                mock.patch("oot_rando.gui_qt.main_window.RandomizerWindow._start_turbo"),
                mock.patch("oot_rando.gui_qt.main_window.RandomizerWindow._restore_last_artifact"),
                mock.patch("oot_rando.midnas_devotion.core.config.default_config_dir", return_value=str(root / "mcfg")),
            ):
                win = RandomizerWindow()
                try:
                    win.state.mods = str(ls_root)
                    with mock.patch.object(
                        win,
                        "_prompt_longshot_channel",
                        side_effect=lambda chans, default_channel=None: next(c for c in chans if c["channel"] == "release candidate"),
                    ):
                        note = win._reconcile_longshot_installation()
                    self.assertIn("release candidate/v3.2.0-rc1", note)
                    self.assertTrue(win.state.mods.endswith("v3.2.0-rc1" + os.sep + "mods"))
                finally:
                    win.close()

    def test_wheel_over_closed_combobox_never_changes_value_and_scrolls_page(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QComboBox, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget
        from oot_rando.gui_qt.theme_qt import install_wheel_guard

        install_wheel_guard()
        scroll = QScrollArea()
        scroll.resize(320, 120)
        body = QWidget()
        lay = QVBoxLayout(body)
        combo = QComboBox(body)
        combo.addItems(["Vanilla", "Shuffled", "Random"])
        combo.setCurrentIndex(1)
        spin = QSpinBox(body)
        spin.setRange(0, 100)
        spin.setValue(42)
        slider = QSlider(Qt.Orientation.Horizontal, body)
        slider.setRange(0, 90)
        slider.setValue(33)
        lay.addWidget(combo)
        lay.addWidget(spin)
        lay.addWidget(slider)
        for _ in range(20):
            spacer = QWidget(body)
            spacer.setMinimumHeight(40)
            lay.addWidget(spacer)
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.show()
        self._app.processEvents()
        try:
            for w in (combo, spin, slider):
                before = scroll.verticalScrollBar().value()
                ev = QWheelEvent(
                    QPointF(8, 8),
                    w.mapToGlobal(QPointF(8, 8)),
                    QPoint(0, -120),
                    QPoint(0, -120),
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase,
                    False,
                )
                QApplication.sendEvent(w, ev)
                self._app.processEvents()
                self.assertGreater(scroll.verticalScrollBar().value(), before)
            self.assertEqual(combo.currentIndex(), 1)
            self.assertEqual(spin.value(), 42)
            self.assertEqual(slider.value(), 33)
        finally:
            scroll.close()


if __name__ == "__main__":
    unittest.main()
