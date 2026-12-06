# Dedicated Multi-Piece Smithy Forging tab for OoT Randomizer Qt shell.
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from oot_rando.catalog import forging
from oot_rando.gui.party_save_card import _icon_search_dirs
from oot_rando.gui_qt.game_overlay_qt import _resolve_hud_icon_candidates
from oot_rando.paths import state_dir
from oot_rando.tracker import game_overlay
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import COLORS
from oot_rando.logic import rando_options

CATEGORY_LABELS: Dict[str, str] = {
    "forging_bag_upgrades": "Bag Upgrades",
    "forging_scales": "Scales",
    "forging_core_items": "Core Gear",
    "forging_fairy_spells": "Fairy Spells",
    "forging_elemental_arrows": "Elemental Arrows",
}

WALLET_BADGES: Dict[int, str] = {
    0: "Child Wallet (200)",
    1: "Adult Wallet (500)",
    2: "Giant's Wallet (1000)",
}

BONUS_BADGES: Dict[str, Tuple[str, ...]] = {
    "golden_scale": ("Golden Scale Swim Speed",),
    "adult_bunny_hood": ("Adult Bunny Hood (+18% Land Speed)",),
}


def forging_mode(options: Dict[str, Any]) -> str:
    """Return 'off', 'standalone', or 'integrated' for the current options dict."""
    if not options or not options.get("multi_piece_forging"):
        return "off"
    if rando_options.is_standalone_forging(options):
        return "standalone"
    return "integrated"


def forging_mode_label(options: Dict[str, Any]) -> str:
    mode = forging_mode(options)
    if mode == "standalone":
        return "Standalone (Vanilla World)"
    if mode == "integrated":
        return "Integrated with Randomizer"
    return "Off"


def forging_summary_counts(options: Dict[str, Any]) -> Tuple[int, int]:
    """Return (active_recipe_count, active_component_count) for the given options."""
    recipes = forging.active_recipes(options)
    components = forging.active_components(options)
    return len(recipes), len(components)


def selected_category_counts(options: Dict[str, Any]) -> Tuple[int, int]:
    """Return (selected_recipe_count, selected_component_count) across checked categories."""
    selected = tuple(r for r in forging.RECIPES if options.get(r.category, True))
    comp_count = sum(len(r.parts) for r in selected)
    return len(selected), comp_count


def forging_digest_rows(options: Dict[str, Any], smithy: Optional[str] = None) -> List[Dict[str, Any]]:
    """Build display rows for the Medigoron & Biggoron Smithy Digest."""
    tier = str(options.get("forging_cost_tier") or "normal")
    if tier not in forging.COST_TIERS:
        tier = "normal"
    master_on = bool(options.get("multi_piece_forging"))
    membership_on = bool(options.get("forging_membership_card", True))
    rows: List[Dict[str, Any]] = []
    for recipe in forging.RECIPES:
        if smithy is not None and recipe.smithy != smithy:
            continue
        cat_on = bool(options.get(recipe.category, True))
        if not cat_on:
            continue
        cost = forging.recipe_cost(recipe, tier)
        w_tier = forging.wallet_tier(cost)
        prereq_parts: List[str] = []
        if recipe.prereq is not None:
            prereq_parts.append(f"{recipe.prereq[0]} >= {recipe.prereq[1]}")
        if recipe.smithy == "biggoron" and membership_on:
            prereq_parts.append("Membership Card")
        rows.append(
            {
                "id": recipe.id,
                "label": recipe.label,
                "ap_item": recipe.ap_item,
                "category": recipe.category,
                "category_label": CATEGORY_LABELS.get(recipe.category, recipe.category),
                "smithy": recipe.smithy,
                "tier": recipe.tier,
                "prereq": " + ".join(prereq_parts) if prereq_parts else "None",
                "cost": cost,
                "wallet_tier": w_tier,
                "wallet_badge": WALLET_BADGES.get(w_tier, "Giant's Wallet (1000)"),
                "components": recipe.components,
                "component_actors": recipe.component_actors,
                "icon_candidates": game_overlay.forging_recipe_icons(recipe.id),
                "part_icons": tuple(game_overlay.forging_component_icon(a) for a in recipe.component_actors),
                "bonus_badges": list(BONUS_BADGES.get(recipe.id, ())),
                "active": master_on and cat_on,
            }
        )
    return rows


def _clear_layout(lay: QVBoxLayout) -> None:
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _make_badge(text: str, bg: str, fg: str, border: str, parent: QWidget) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setStyleSheet(
        f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
        "border-radius: 9px; padding: 2px 8px; font-size: 8.5pt; font-weight: 600;"
    )
    lbl.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return lbl


class ForgingPageQt(QWidget):
    """Dedicated Forging tab: Standalone/Integrated mode, options, and live Smithy Digest."""

    options_changed = Signal(dict)
    generate_requested = Signal()

    def __init__(
        self,
        state: QtAppState,
        *,
        on_generate: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._on_generate = on_generate
        self._syncing = False
        self.category_cbs: Dict[str, QCheckBox] = {}
        self._medigoron_rows: List[Dict[str, Any]] = []
        self._biggoron_rows: List[Dict[str, Any]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        scroll = QScrollArea(self)
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)

        body = QWidget(scroll)
        body.setObjectName("PageScrollBody")
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 6, 12)
        body_lay.setSpacing(12)
        scroll.setWidget(body)

        # 1. Header & Mode Switcher Card
        mode_card = QFrame(body)
        mode_card.setObjectName("Card")
        mc_lay = QVBoxLayout(mode_card)
        mc_lay.setContentsMargins(20, 16, 20, 16)
        mc_lay.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.master_cb = QCheckBox("Enable Multi-Piece Smithy Forging", mode_card)
        self.master_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.master_cb.setStyleSheet("font-size: 11.5pt; font-weight: 700;")
        self.master_cb.toggled.connect(self._on_master_toggled)
        top_row.addWidget(self.master_cb)

        self.mode_pill = QLabel("Off", mode_card)
        top_row.addWidget(self.mode_pill)
        top_row.addStretch(1)

        self.counts_lbl = QLabel("", mode_card)
        self.counts_lbl.setObjectName("ValueLabel")
        top_row.addWidget(self.counts_lbl)
        mc_lay.addLayout(top_row)

        switcher_row = QHBoxLayout()
        switcher_row.setSpacing(8)
        mode_lbl = QLabel("PLAY MODE", mode_card)
        mode_lbl.setObjectName("FieldLabel")
        switcher_row.addWidget(mode_lbl)

        self.btn_standalone = QPushButton("Standalone (Vanilla World)", mode_card)
        self.btn_standalone.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_standalone.clicked.connect(self._apply_standalone_mode)
        switcher_row.addWidget(self.btn_standalone)

        self.btn_integrated = QPushButton("Integrated with Randomizer", mode_card)
        self.btn_integrated.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_integrated.clicked.connect(self._apply_integrated_mode)
        switcher_row.addWidget(self.btn_integrated)
        switcher_row.addStretch(1)
        mc_lay.addLayout(switcher_row)

        self.mode_note_lbl = QLabel("", mode_card)
        self.mode_note_lbl.setObjectName("SmallLabel")
        self.mode_note_lbl.setWordWrap(True)
        mc_lay.addWidget(self.mode_note_lbl)

        body_lay.addWidget(mode_card)

        # 2. Settings Bar Card
        cfg_card = QFrame(body)
        cfg_card.setObjectName("Card")
        cfg_lay = QVBoxLayout(cfg_card)
        cfg_lay.setContentsMargins(20, 14, 20, 14)
        cfg_lay.setSpacing(10)

        cfg_hdr = QLabel("SMITHY RULES & CATEGORIES", cfg_card)
        cfg_hdr.setObjectName("FieldLabel")
        cfg_lay.addWidget(cfg_hdr)

        rules_row = QHBoxLayout()
        rules_row.setSpacing(16)

        mc_col = QVBoxLayout()
        mc_col.setSpacing(2)
        self.membership_cb = QCheckBox("Biggoron Membership Card (Adult Trade Claim Check)", cfg_card)
        self.membership_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.membership_cb.toggled.connect(
            lambda checked: self._update_option("forging_membership_card", bool(checked))
        )
        mc_col.addWidget(self.membership_cb)

        mc_hint = QLabel(
            "Keeps the vanilla Adult Trade Quest intact; the persistent Membership Card unlocks both claiming Biggoron's Sword and Biggoron's final-tier upgrades.",
            cfg_card,
        )
        mc_hint.setObjectName("SmallLabel")
        mc_hint.setWordWrap(True)
        mc_col.addWidget(mc_hint)
        rules_row.addLayout(mc_col, 1)

        tier_col = QVBoxLayout()
        tier_col.setSpacing(4)
        tier_lbl = QLabel("RUPEE COST TIER", cfg_card)
        tier_lbl.setObjectName("FieldLabel")
        tier_col.addWidget(tier_lbl)
        self.cost_tier_combo = QComboBox(cfg_card)
        self.cost_tier_combo.setMinimumWidth(140)
        self.cost_tier_combo.addItem("Low", "low")
        self.cost_tier_combo.addItem("Normal", "normal")
        self.cost_tier_combo.addItem("High", "high")
        self.cost_tier_combo.currentIndexChanged.connect(self._on_cost_tier_changed)
        tier_col.addWidget(self.cost_tier_combo)
        rules_row.addLayout(tier_col)
        cfg_lay.addLayout(rules_row)

        rule_line = QFrame(cfg_card)
        rule_line.setObjectName("RuleLine")
        cfg_lay.addWidget(rule_line)

        cats_row = QHBoxLayout()
        cats_row.setSpacing(14)
        for opt_name in forging.CATEGORY_OPTIONS:
            cb = QCheckBox(CATEGORY_LABELS[opt_name], cfg_card)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.toggled.connect(lambda checked, key=opt_name: self._update_option(key, bool(checked)))
            cats_row.addWidget(cb)
            self.category_cbs[opt_name] = cb
        cats_row.addStretch(1)
        cfg_lay.addLayout(cats_row)

        body_lay.addWidget(cfg_card)

        # 3. Live Two-Column Smithy Digest
        digest_row = QHBoxLayout()
        digest_row.setSpacing(12)

        # Left: Medigoron's Smithy
        medi_card = QFrame(body)
        medi_card.setObjectName("Card")
        medi_lay = QVBoxLayout(medi_card)
        medi_lay.setContentsMargins(18, 16, 18, 16)
        medi_lay.setSpacing(8)

        medi_hdr_row = QHBoxLayout()
        medi_hdr_row.setSpacing(8)
        medi_ic = QLabel(medi_card)
        medi_pm = _resolve_hud_icon_candidates(("Forge_Medigoron",), [Path(d) for d in _icon_search_dirs(state_dir() / "icons")], 26, owned=True)
        if not medi_pm.isNull():
            medi_ic.setPixmap(medi_pm)
            medi_hdr_row.addWidget(medi_ic)
        medi_title = QLabel("Medigoron's Smithy", medi_card)
        medi_title.setObjectName("CardHeading")
        medi_hdr_row.addWidget(medi_title, 1)
        medi_badge = _make_badge(
            "Goron City — Child & Adult",
            COLORS["green_soft"],
            COLORS["green_dark"],
            COLORS["green"],
            medi_card,
        )
        medi_hdr_row.addWidget(medi_badge)
        medi_lay.addLayout(medi_hdr_row)

        medi_sub = QLabel(
            "Lower & mid-tier gear, Tier 2 bags, Silver Scale, Din's Fire, Farore's Wind, and Fire Arrows.",
            medi_card,
        )
        medi_sub.setObjectName("SmallLabel")
        medi_sub.setWordWrap(True)
        medi_lay.addWidget(medi_sub)

        self._medi_host = QWidget(medi_card)
        self._medi_cards_lay = QVBoxLayout(self._medi_host)
        self._medi_cards_lay.setContentsMargins(0, 4, 0, 0)
        self._medi_cards_lay.setSpacing(7)
        medi_lay.addWidget(self._medi_host)
        medi_lay.addStretch(1)
        digest_row.addWidget(medi_card, 1)

        # Right: Biggoron's Forge
        big_card = QFrame(body)
        big_card.setObjectName("Card")
        big_lay = QVBoxLayout(big_card)
        big_lay.setContentsMargins(18, 16, 18, 16)
        big_lay.setSpacing(8)

        big_hdr_row = QHBoxLayout()
        big_hdr_row.setSpacing(8)
        big_ic = QLabel(big_card)
        big_pm = _resolve_hud_icon_candidates(("Forge_Biggoron",), [Path(d) for d in _icon_search_dirs(state_dir() / "icons")], 26, owned=True)
        if not big_pm.isNull():
            big_ic.setPixmap(big_pm)
            big_hdr_row.addWidget(big_ic)
        big_title = QLabel("Biggoron's Forge", big_card)
        big_title.setObjectName("CardHeading")
        big_hdr_row.addWidget(big_title, 1)
        self.biggoron_card_badge = _make_badge(
            "Membership Card",
            COLORS["gold_soft"],
            COLORS["gold_text"],
            COLORS["gold"],
            big_card,
        )
        big_hdr_row.addWidget(self.biggoron_card_badge)
        big_lay.addLayout(big_hdr_row)

        big_sub = QLabel(
            "Death Mountain Summit — Adult only. Final-tier bags, Golden Scale, Longshot, Hammer, Mirror Shield, Boots, Adult Bunny Hood, Nayru's Love, Ice & Light Arrows.",
            big_card,
        )
        big_sub.setObjectName("SmallLabel")
        big_sub.setWordWrap(True)
        big_lay.addWidget(big_sub)

        self._big_host = QWidget(big_card)
        self._big_cards_lay = QVBoxLayout(self._big_host)
        self._big_cards_lay.setContentsMargins(0, 4, 0, 0)
        self._big_cards_lay.setSpacing(7)
        big_lay.addWidget(self._big_host)
        big_lay.addStretch(1)
        digest_row.addWidget(big_card, 1)

        body_lay.addLayout(digest_row)
        body_lay.addStretch(1)

        # 4. Bottom Action Bar
        cta_card = QFrame(self)
        cta_card.setObjectName("Card")
        cta_lay = QHBoxLayout(cta_card)
        cta_lay.setContentsMargins(20, 12, 20, 12)
        cta_lay.setSpacing(12)

        self.cta_summary_lbl = QLabel("", cta_card)
        self.cta_summary_lbl.setObjectName("SmallLabel")
        self.cta_summary_lbl.setWordWrap(True)
        cta_lay.addWidget(self.cta_summary_lbl, 1)

        self.tracker_btn = QPushButton("Open Smithing Tracker…", cta_card)
        self.tracker_btn.setObjectName("SecondaryButton")
        self.tracker_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tracker_btn.setToolTip("Open the live Medigoron & Biggoron Smithing Tracker window")
        self.tracker_btn.clicked.connect(self._open_smithing_tracker)
        cta_lay.addWidget(self.tracker_btn)

        self.generate_btn = QPushButton("Generate Seed with These Forging Settings", cta_card)
        self.generate_btn.setObjectName("GoldButton")
        self.generate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.generate_btn.clicked.connect(self._on_generate_clicked)
        cta_lay.addWidget(self.generate_btn)
        outer.addWidget(cta_card)

        self.state.full_options_changed.connect(self._sync_from_state)
        self._sync_from_state(self.state.get_full_options())

    def _on_master_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self.state.update_forging_options(multi_piece_forging=bool(checked))

    def _apply_standalone_mode(self) -> None:
        if self._syncing:
            return
        self.state.set_forging_standalone()

    def _apply_integrated_mode(self) -> None:
        if self._syncing:
            return
        self.state.set_forging_integrated()

    def _on_cost_tier_changed(self, _index: int) -> None:
        if self._syncing:
            return
        tier = str(self.cost_tier_combo.currentData() or "normal")
        self.state.update_forging_options(forging_cost_tier=tier)

    def _update_option(self, key: str, value: Any) -> None:
        if self._syncing:
            return
        self.state.update_forging_options(**{key: value})

    def _open_smithing_tracker(self) -> None:
        from oot_rando.gui_qt.tracker_page_qt import SmithingTrackerWindow
        win = getattr(self, "_smithing_win", None)
        if win is not None and win.isVisible():
            win.raise_()
            win.activateWindow()
            win.refresh_from_state()
            return
        win = SmithingTrackerWindow(self.state, parent=self)
        self._smithing_win = win
        win.show()

    def _on_generate_clicked(self) -> None:
        self.generate_requested.emit()
        if self._on_generate is not None:
            self._on_generate()

    def _render_smithy_column(self, lay: QVBoxLayout, host: QWidget, rows: List[Dict[str, Any]]) -> None:
        _clear_layout(lay)
        if not rows:
            empty = QLabel("No categories selected in this smithy.", host)
            empty.setObjectName("SmallLabel")
            lay.addWidget(empty)
            return

        dirs = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        for row in rows:
            active = bool(row["active"])
            card = QFrame(host)
            bg = COLORS["field"] if active else COLORS["page"]
            bd = COLORS["line_strong"] if active else COLORS["line"]
            card.setStyleSheet(
                f"QFrame {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 7px; }}"
            )
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(10, 8, 10, 8)
            c_lay.setSpacing(4)

            top = QHBoxLayout()
            top.setSpacing(6)
            rec_pm = _resolve_hud_icon_candidates(row.get("icon_candidates") or (), dirs, 22, owned=active, ghost_unowned=not active)
            if not rec_pm.isNull():
                ic_lbl = QLabel(card)
                ic_lbl.setPixmap(rec_pm)
                ic_lbl.setStyleSheet("background: transparent; border: none;")
                top.addWidget(ic_lbl)
            name_lbl = QLabel(row["label"], card)
            name_lbl.setStyleSheet(
                f"font-weight: 700; color: {COLORS['text'] if active else COLORS['muted']}; background: transparent; border: none;"
            )
            top.addWidget(name_lbl, 1)

            cost_lbl = _make_badge(
                f"{row['cost']} r",
                COLORS["amber_soft"],
                COLORS["amber_text"],
                COLORS["amber"],
                card,
            )
            top.addWidget(cost_lbl)

            wallet_bg = COLORS["green_soft"] if row["wallet_tier"] == 0 else COLORS["gold_soft"]
            wallet_fg = COLORS["green_dark"] if row["wallet_tier"] == 0 else COLORS["gold_text"]
            wallet_bd = COLORS["green"] if row["wallet_tier"] == 0 else COLORS["gold"]
            wallet_lbl = _make_badge(row["wallet_badge"], wallet_bg, wallet_fg, wallet_bd, card)
            top.addWidget(wallet_lbl)
            c_lay.addLayout(top)

            prereq_lbl = QLabel(f"Prereq: {row['prereq']}", card)
            prereq_lbl.setObjectName("SmallLabel")
            prereq_lbl.setStyleSheet(f"color: {COLORS['muted']}; font-size: 8.5pt; background: transparent; border: none;")
            c_lay.addWidget(prereq_lbl)

            comps_row = QHBoxLayout()
            comps_row.setSpacing(6)
            for c_name, p_tok in zip(row["components"], row.get("part_icons") or ()):
                p_pm = _resolve_hud_icon_candidates((p_tok,), dirs, 18, owned=active, ghost_unowned=not active)
                if not p_pm.isNull():
                    p_ic = QLabel(card)
                    p_ic.setPixmap(p_pm)
                    p_ic.setToolTip(c_name)
                    p_ic.setStyleSheet("background: transparent; border: none;")
                    comps_row.addWidget(p_ic)
                p_lbl = QLabel(c_name, card)
                p_lbl.setStyleSheet(
                    f"color: {COLORS['text'] if active else COLORS['muted']}; font-size: 8.8pt; background: transparent; border: none;"
                )
                comps_row.addWidget(p_lbl)
            comps_row.addStretch(1)
            c_lay.addLayout(comps_row)

            if row["bonus_badges"]:
                b_row = QHBoxLayout()
                b_row.setSpacing(6)
                for btxt in row["bonus_badges"]:
                    b_row.addWidget(_make_badge(btxt, COLORS["green_soft"], COLORS["green_dark"], COLORS["green"], card))
                b_row.addStretch(1)
                c_lay.addLayout(b_row)

            lay.addWidget(card)

    def _sync_from_state(self, options: Dict[str, Any]) -> None:
        self._syncing = True
        try:
            master_on = bool(options.get("multi_piece_forging"))
            self.master_cb.setChecked(master_on)
            self.membership_cb.setChecked(bool(options.get("forging_membership_card", True)))
            tier = str(options.get("forging_cost_tier") or "normal")
            idx = self.cost_tier_combo.findData(tier)
            if idx >= 0:
                self.cost_tier_combo.setCurrentIndex(idx)
            for opt_name, cb in self.category_cbs.items():
                cb.setChecked(bool(options.get(opt_name, True)))

            mode = forging_mode(options)
            mode_text = forging_mode_label(options)
            self.mode_pill.setText(mode_text)
            if mode == "standalone":
                self.mode_pill.setStyleSheet(
                    f"background-color: {COLORS['amber_soft']}; color: {COLORS['amber_text']}; "
                    f"border: 1px solid {COLORS['amber']}; border-radius: 10px; padding: 3px 10px; font-weight: 700;"
                )
                self.btn_standalone.setObjectName("GoldButton")
                self.btn_integrated.setObjectName("SecondaryButton")
                self.mode_note_lbl.setText(
                    "Standalone (Vanilla World) active: other shuffles (chests, NPCs, shops, skulltulas, keys, souls) are OFF. "
                    "Crafting components are placed into early-reachable vanilla chests while keeping the rest of the world vanilla."
                )
            elif mode == "integrated":
                self.mode_pill.setStyleSheet(
                    f"background-color: {COLORS['green_soft']}; color: {COLORS['green_dark']}; "
                    f"border: 1px solid {COLORS['green']}; border-radius: 10px; padding: 3px 10px; font-weight: 700;"
                )
                self.btn_standalone.setObjectName("SecondaryButton")
                self.btn_integrated.setObjectName("GoldButton")
                self.mode_note_lbl.setText(
                    "Integrated with Randomizer active: forging components mix seamlessly with your active randomizer shuffles. "
                    "Switching to Standalone (Vanilla World) will turn off chest/world shuffles."
                )
            else:
                self.mode_pill.setStyleSheet(
                    f"background-color: {COLORS['field']}; color: {COLORS['muted']}; "
                    f"border: 1px solid {COLORS['line_strong']}; border-radius: 10px; padding: 3px 10px; font-weight: 700;"
                )
                self.btn_standalone.setObjectName("SecondaryButton")
                self.btn_integrated.setObjectName("SecondaryButton")
                self.mode_note_lbl.setText(
                    "Multi-Piece Smithy Forging is currently OFF. Enable the master toggle or pick Standalone (Vanilla World) "
                    "— note: Standalone turns off other randomizer shuffles."
                )
            for btn in (self.btn_standalone, self.btn_integrated):
                btn.style().unpolish(btn)
                btn.style().polish(btn)

            active_rec, active_comp = forging_summary_counts(options)
            sel_rec, sel_comp = selected_category_counts(options)
            if master_on:
                self.counts_lbl.setText(f"{active_rec} recipes / {active_comp} components active")
            else:
                self.counts_lbl.setText(f"0 recipes / 0 components active ({sel_rec} / {sel_comp} selected)")

            membership_on = bool(options.get("forging_membership_card", True))
            if membership_on:
                self.biggoron_card_badge.setText("Membership Card Required")
                self.biggoron_card_badge.setStyleSheet(
                    f"background-color: {COLORS['gold_soft']}; color: {COLORS['gold_text']}; "
                    f"border: 1px solid {COLORS['gold']}; border-radius: 9px; padding: 2px 8px; font-size: 8.5pt; font-weight: 600;"
                )
            else:
                self.biggoron_card_badge.setText("Open (No Membership Card)")
                self.biggoron_card_badge.setStyleSheet(
                    f"background-color: {COLORS['field']}; color: {COLORS['muted']}; "
                    f"border: 1px solid {COLORS['line_strong']}; border-radius: 9px; padding: 2px 8px; font-size: 8.5pt; font-weight: 600;"
                )

            self._medigoron_rows = forging_digest_rows(options, smithy="medigoron")
            self._biggoron_rows = forging_digest_rows(options, smithy="biggoron")
            self._render_smithy_column(self._medi_cards_lay, self._medi_host, self._medigoron_rows)
            self._render_smithy_column(self._big_cards_lay, self._big_host, self._biggoron_rows)

            if master_on:
                self.cta_summary_lbl.setText(
                    f"Mode: {mode_text} · {active_rec} recipes / {active_comp} components · Cost tier: {tier.title()}"
                )
            else:
                self.cta_summary_lbl.setText("Forging is Off — seed will generate with your New seed tab settings.")
        finally:
            self._syncing = False
        self.options_changed.emit(dict(options))
