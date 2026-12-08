# Classic Help page ported 1:1 to v0.8.5 (with 4-step first-time tutorial) in native PySide6.
from pathlib import Path
from typing import Callable, Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from oot_rando import __version__
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import COLORS
TITLE = "0400486024DEC000"
from oot_rando.randomizer.randomizer_core import GENERATOR_VERSION

TUTORIAL = [
    (
        "setup",
        "Tell the app where your game is",
        "Open Setup and choose two things: your game file (.nup) and the mods folder. On a PC port "
        "(Hookshot, Longshot…), the mods folder sits next to the game exe. On an emulator, it is the title "
        f"folder {TITLE} in the emulator's load folder. A green tick under each field means it was recognised. "
        "You only do this once.",
        "Open Setup ›",
        "setup",
    ),
    (
        "seed",
        "Create your first seed",
        "Open New seed and pick an adventure: each card is a ready-made set of settings, so you can "
        "generate right away and change details later. Close the game, then click Generate and install: "
        "the seed is written straight into the mods folder.",
        "Create a seed ›",
        "newseed",
    ),
    (
        "save",
        "Start a new game and save once",
        "Launch the game and start a new file (an old save belongs to another seed). Play past the intro, "
        "then save: the tracker finds the newest save by itself and links it to this seed.",
        None,
        None,
    ),
    (
        "play",
        "Play and follow your progress",
        "Home shows how many locations you found and what is in reach now. The Tracker lists every location: "
        "Available means your items let you get it. It updates each time the game saves, and live while "
        "the game runs.",
        "Open the tracker ›",
        "tracker",
    ),
]

HELP_SECTIONS = [
    (
        "Prepare a game",
        "In Setup, choose your .nup file and the mods folder. In New seed, pick an adventure, then click "
        "Generate and install: the seed is written straight into the mods folder. Close the game during installation.",
    ),
    (
        "Play on a PC port (Hookshot, Longshot...)",
        "Choose the mods folder next to the game exe (hookshot.exe, longshot.exe...). Each seed is installed "
        "in its own sub-folder. Only one seed of this application stays active at a time; the previous one is archived.",
    ),
    (
        "Track the exploration",
        "The tracker follows the most recent save by itself. Locations are updated after the game saves. "
        "Rewards of completed checks appear next to their name.",
    ),
    (
        "Understand the states",
        "Available: the logic estimates you can get the reward with your inventory. Blocked: a known condition "
        "is missing. Unknown: the data does not allow a conclusion. These locations stay visible by default.",
    ),
    (
        "Keep the right save",
        "Generate a new seed, start a new game, then save after the intro. The tracker picks the newest save; "
        "choose another in Setup. An old save cannot be linked automatically. The tracker never changes its files.",
    ),
    (
        "Repeatable sources",
        "In a new seed, the shuffled reward can only be picked up once. Then pots, bushes, crates, beehives, "
        "rocks and trees go back to their vanilla loot. Old seeds keep their rules.",
    ),
    (
        "Compatibility",
        "The glitchless logic is built in (remake world, derived from the Archipelago OoT rules). Some remake "
        "matches are approximate. Small keys stay in place. Only settings supported by the generator are offered.",
    ),
]


class StepBadge(QWidget):
    """Circular tutorial badge: done (green ✓), on (gold number), or off (muted number)."""

    def __init__(self, number: str = "1", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._state = "off"
        self._text = number
        self.setFixedSize(28, 28)

    def set_state(self, state: str, number: str) -> None:
        self._state = state
        self._text = "✓" if state == "done" else str(number)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._state == "done":
            bg, fg = COLORS["green"], "#ffffff"
        elif self._state == "on":
            bg, fg = COLORS["gold"], COLORS["gold_text"]
        else:
            bg, fg = COLORS["line"], COLORS["muted"]
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawEllipse(1, 1, 26, 26)
        painter.setPen(QColor(fg))
        f = QFont(self.font())
        f.setBold(True)
        f.setPointSize(10)
        painter.setFont(f)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)


class HelpPageQt(QWidget):
    def __init__(
        self,
        state: QtAppState,
        *,
        on_navigate: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._on_navigate = on_navigate
        self._tutorial_marks: Dict[str, StepBadge] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        body = QWidget(scroll)
        body.setObjectName("PageScrollBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 6, 16)
        lay.setSpacing(14)
        scroll.setWidget(body)

        # 4-Step First-Time Tutorial Card
        tut_card = QFrame(body)
        tut_card.setObjectName("Card")
        t_lay = QVBoxLayout(tut_card)
        t_lay.setContentsMargins(24, 20, 24, 22)
        t_lay.setSpacing(10)

        t_title = QLabel("First time here? Start in 4 steps", tut_card)
        t_title.setObjectName("CardHeading")
        t_lay.addWidget(t_title)

        t_sub = QLabel(
            "Follow these steps in order. Each one is ticked as soon as the app sees it done.",
            tut_card,
        )
        t_sub.setObjectName("MutedLabel")
        t_sub.setWordWrap(True)
        t_lay.addWidget(t_sub)
        t_lay.addSpacing(4)

        for idx, (key, title, text, btn_text, page_key) in enumerate(TUTORIAL):
            if idx:
                rule = QFrame(tut_card)
                rule.setObjectName("RuleLine")
                t_lay.addWidget(rule)
            row = QHBoxLayout()
            row.setContentsMargins(0, 4, 0, 4)
            row.setSpacing(16)

            badge = StepBadge(str(idx + 1), tut_card)
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            self._tutorial_marks[key] = badge

            col = QVBoxLayout()
            col.setSpacing(3)
            h_lbl = QLabel(title, tut_card)
            h_lbl.setObjectName("ValueLabel")
            col.addWidget(h_lbl)

            p_lbl = QLabel(text, tut_card)
            p_lbl.setObjectName("MutedLabel")
            p_lbl.setWordWrap(True)
            col.addWidget(p_lbl)

            if btn_text and page_key:
                lnk = QPushButton(btn_text, tut_card)
                lnk.setObjectName("LinkButton")
                lnk.setCursor(Qt.CursorShape.PointingHandCursor)
                lnk.clicked.connect(lambda _=False, pk=page_key: self._go(pk))
                col.addWidget(lnk, 0, Qt.AlignmentFlag.AlignLeft)

            row.addLayout(col, 1)
            t_lay.addLayout(row)

        rule_end = QFrame(tut_card)
        rule_end.setObjectName("RuleLine")
        t_lay.addWidget(rule_end)

        further = QLabel(
            "Going further: play with friends in Multiworld, keep several adventures side by side "
            "with My Games (turn it on in Setup), or look up where every item is in Spoiler.",
            tut_card,
        )
        further.setObjectName("SmallLabel")
        further.setWordWrap(True)
        t_lay.addWidget(further)

        lay.addWidget(tut_card)

        more_lbl = QLabel("MORE DETAILS", body)
        more_lbl.setObjectName("FieldLabel")
        more_lbl.setContentsMargins(2, 6, 0, 0)
        lay.addWidget(more_lbl)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        for idx, (heading, text) in enumerate(HELP_SECTIONS):
            card = QFrame(body)
            card.setObjectName("Card")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(24, 20, 24, 22)
            c_lay.setSpacing(4)

            num_lbl = QLabel(f"{idx + 1:02d}", card)
            num_lbl.setObjectName("FieldLabel")
            c_lay.addWidget(num_lbl)

            h_lbl = QLabel(heading, card)
            h_lbl.setObjectName("CardHeading")
            c_lay.addWidget(h_lbl)

            t_lbl = QLabel(text, card)
            t_lbl.setObjectName("MutedLabel")
            t_lbl.setWordWrap(True)
            t_lbl.setContentsMargins(0, 4, 0, 0)
            c_lay.addWidget(t_lbl)
            c_lay.addStretch(1)

            grid.addWidget(card, idx // 2, idx % 2)

        lay.addLayout(grid)

        ver_row = QHBoxLayout()
        ver_row.setSpacing(10)
        ver_lbl = QLabel(
            "Application version: " + __version__ + " (generator " + str(GENERATOR_VERSION) + ").",
            body,
        )
        ver_row.addWidget(ver_lbl)

        upd_lnk = QPushButton("Updates are in Setup ›", body)
        upd_lnk.setObjectName("LinkButton")
        upd_lnk.setCursor(Qt.CursorShape.PointingHandCursor)
        upd_lnk.clicked.connect(lambda: self._go("setup"))
        ver_row.addWidget(upd_lnk)
        ver_row.addStretch(1)
        lay.addLayout(ver_row)
        lay.addStretch(1)

        self.state.state_changed.connect(self.update_tutorial)
        self.update_tutorial()

    def _go(self, page_key: str) -> None:
        if self._on_navigate is not None:
            self._on_navigate(page_key)

    def update_tutorial(self) -> None:
        st = self.state
        nup = (st.nup or "").strip()
        mods = (st.mods or "").strip()
        done = {
            "setup": bool(nup) and Path(nup).is_file() and bool(mods) and Path(mods).is_dir(),
            "seed": bool(st.artifact),
            "save": bool(st.tracker) and getattr(st.tracker, "link", None) == "linked",
        }
        done["play"] = done["save"] and bool(st.tracker_counts) and st.tracker_counts.get("done", 0) > 0
        current = next((k for k, *_ in TUTORIAL if not done[k]), None)
        for idx, (key, *_) in enumerate(TUTORIAL):
            state_str = "done" if done[key] else ("on" if key == current else "off")
            self._tutorial_marks[key].set_state(state_str, str(idx + 1))
