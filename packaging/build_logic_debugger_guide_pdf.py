#!/usr/bin/env python3
"""Builds the standalone OoTR Logic & Telemetry Inspector PDF user manual.

Uses a clean Flat ODT (.fodt) layout with static Noto Sans / Noto Sans Mono fonts
exported through LibreOffice Writer (`soffice --headless --convert-to pdf`) to a
temporary staging directory and atomically moved into `dist/OoTR-Logic-Debugger-Guide.pdf`.
"""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.sax.saxutils as sax

ROOT = Path(__file__).resolve().parent.parent
OUT_PDF = ROOT / "dist" / "OoTR-Logic-Debugger-Guide.pdf"


def esc(s: str) -> str:
    return sax.escape(s)


def code_span(s: str) -> str:
    return f'<text:span text:style-name="CodeSpan">{esc(s)}</text:span>'


def bold_span(s: str) -> str:
    return f'<text:span text:style-name="BoldSpan">{esc(s)}</text:span>'


def build_fodt() -> str:
    win_log_path = r"%LOCALAPPDATA%\ootr-logic-debugger\logs"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
  xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
  xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
  xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
  xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
  office:version="1.3" office:mimetype="application/vnd.oasis.opendocument.text">
  <office:font-face-decls>
    <style:font-face style:name="Noto Sans" svg:font-family="'Noto Sans'" style:font-family-generic="swiss" xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"/>
    <style:font-face style:name="Noto Sans Mono" svg:font-family="'Noto Sans Mono'" style:font-family-generic="modern" style:font-pitch="fixed" xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"/>
  </office:font-face-decls>
  <office:automatic-styles>
    <style:page-layout style:name="pm1">
      <style:page-layout-properties fo:page-width="8.5in" fo:page-height="11in"
        fo:margin-top="0.52in" fo:margin-bottom="0.52in" fo:margin-left="0.58in" fo:margin-right="0.58in"/>
      <style:footer-style>
        <style:header-footer-properties fo:min-height="0.24in" fo:margin-top="0.10in"/>
      </style:footer-style>
    </style:page-layout>

    <style:style style:name="BannerTitle" style:family="paragraph">
      <style:paragraph-properties fo:background-color="#0f172a" fo:padding-top="0.13in" fo:padding-bottom="0.03in" fo:padding-left="0.18in" fo:padding-right="0.18in" fo:keep-with-next="always"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="16.5pt" fo:font-weight="bold" fo:color="#f8fafc"/>
    </style:style>
    <style:style style:name="BannerSub" style:family="paragraph">
      <style:paragraph-properties fo:background-color="#0f172a" fo:padding-top="0.0in" fo:padding-bottom="0.12in" fo:padding-left="0.18in" fo:padding-right="0.18in" fo:margin-bottom="0.10in" fo:border-bottom="3pt solid #14b8a6"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="9.3pt" fo:color="#cbd5e1"/>
    </style:style>
    <style:style style:name="Callout" style:family="paragraph">
      <style:paragraph-properties fo:background-color="#f0fdfa" fo:border-left="3.5pt solid #0d9488" fo:padding="0.09in" fo:margin-top="0.03in" fo:margin-bottom="0.09in" fo:line-height="128%" fo:keep-together="always"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="9.2pt" fo:color="#1e293b"/>
    </style:style>
    <style:style style:name="NewBox" style:family="paragraph">
      <style:paragraph-properties fo:background-color="#eff6ff" fo:border-left="3.5pt solid #2563eb" fo:padding="0.09in" fo:margin-top="0.03in" fo:margin-bottom="0.10in" fo:line-height="128%" fo:keep-together="always"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="9.1pt" fo:color="#1e293b"/>
    </style:style>
    <style:style style:name="WarnBox" style:family="paragraph">
      <style:paragraph-properties fo:background-color="#fffbeb" fo:border-left="3.5pt solid #d97706" fo:padding="0.09in" fo:margin-top="0.08in" fo:margin-bottom="0.06in" fo:line-height="128%" fo:keep-together="always"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="9.1pt" fo:color="#1e293b"/>
    </style:style>
    <style:style style:name="H2" style:family="paragraph">
      <style:paragraph-properties fo:margin-top="0.12in" fo:margin-bottom="0.05in" fo:border-bottom="1.2pt solid #cbd5e1" fo:padding-bottom="0.025in" fo:keep-with-next="always"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="12pt" fo:font-weight="bold" fo:color="#0f172a"/>
    </style:style>
    <style:style style:name="BodyP" style:family="paragraph">
      <style:paragraph-properties fo:margin-top="0.02in" fo:margin-bottom="0.045in" fo:line-height="126%"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="9.2pt" fo:color="#1e293b"/>
    </style:style>
    <style:style style:name="BulletP" style:family="paragraph">
      <style:paragraph-properties fo:margin-left="0.22in" fo:text-indent="-0.14in" fo:margin-top="0.018in" fo:margin-bottom="0.04in" fo:line-height="126%" fo:keep-together="always"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="9.2pt" fo:color="#1e293b"/>
    </style:style>
    <style:style style:name="SubBulletP" style:family="paragraph">
      <style:paragraph-properties fo:margin-left="0.44in" fo:text-indent="-0.14in" fo:margin-top="0.012in" fo:margin-bottom="0.032in" fo:line-height="125%" fo:keep-together="always"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="9.0pt" fo:color="#334155"/>
    </style:style>
    <style:style style:name="FooterP" style:family="paragraph">
      <style:paragraph-properties fo:text-align="end" fo:border-top="0.5pt solid #e2e8f0" fo:padding-top="0.04in"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="8.3pt" fo:color="#64748b"/>
    </style:style>

    <style:style style:name="BoldSpan" style:family="text">
      <style:text-properties fo:font-weight="bold" fo:color="#0f172a"/>
    </style:style>
    <style:style style:name="CodeSpan" style:family="text">
      <style:text-properties style:font-name="Noto Sans Mono" fo:font-size="8.3pt" fo:background-color="#f1f5f9" fo:color="#0f172a"/>
    </style:style>
    <style:style style:name="CritSpan" style:family="text">
      <style:text-properties fo:font-weight="bold" fo:color="#b91c1c"/>
    </style:style>
    <style:style style:name="HighSpan" style:family="text">
      <style:text-properties fo:font-weight="bold" fo:color="#c2410c"/>
    </style:style>
    <style:style style:name="MedSpan" style:family="text">
      <style:text-properties fo:font-weight="bold" fo:color="#b45309"/>
    </style:style>

    <!-- Table 1 (Tabs: 1.9in + 5.44in = 7.34in) -->
    <style:style style:name="Tbl1" style:family="table">
      <style:table-properties style:width="7.34in" fo:margin-top="0.04in" fo:margin-bottom="0.08in" table:align="left"/>
    </style:style>
    <style:style style:name="Tbl1.ColA" style:family="table-column">
      <style:table-column-properties style:column-width="1.90in"/>
    </style:style>
    <style:style style:name="Tbl1.ColB" style:family="table-column">
      <style:table-column-properties style:column-width="5.44in"/>
    </style:style>

    <!-- Table 2 (Anomalies: 0.95in + 2.55in + 3.84in = 7.34in) -->
    <style:style style:name="Tbl2" style:family="table">
      <style:table-properties style:width="7.34in" fo:margin-top="0.04in" fo:margin-bottom="0.08in" table:align="left"/>
    </style:style>
    <style:style style:name="Tbl2.ColA" style:family="table-column">
      <style:table-column-properties style:column-width="0.95in"/>
    </style:style>
    <style:style style:name="Tbl2.ColB" style:family="table-column">
      <style:table-column-properties style:column-width="2.55in"/>
    </style:style>
    <style:style style:name="Tbl2.ColC" style:family="table-column">
      <style:table-column-properties style:column-width="3.84in"/>
    </style:style>

    <style:style style:name="TrKeep" style:family="table-row">
      <style:table-row-properties fo:keep-together="always"/>
    </style:style>
    <style:style style:name="ThCell" style:family="table-cell">
      <style:table-cell-properties fo:background-color="#1e293b" fo:padding="0.065in" fo:border="0.5pt solid #1e293b"/>
    </style:style>
    <style:style style:name="TdCell" style:family="table-cell">
      <style:table-cell-properties fo:background-color="#ffffff" fo:padding="0.06in" fo:border-bottom="0.5pt solid #cbd5e1" fo:border-top="none" fo:border-left="none" fo:border-right="none"/>
    </style:style>
    <style:style style:name="TdCellAlt" style:family="table-cell">
      <style:table-cell-properties fo:background-color="#f8fafc" fo:padding="0.06in" fo:border-bottom="0.5pt solid #cbd5e1" fo:border-top="none" fo:border-left="none" fo:border-right="none"/>
    </style:style>
    <style:style style:name="ThP" style:family="paragraph">
      <style:text-properties style:font-name="Noto Sans" fo:font-size="8.8pt" fo:font-weight="bold" fo:color="#f8fafc"/>
    </style:style>
    <style:style style:name="TdP" style:family="paragraph">
      <style:paragraph-properties fo:line-height="123%"/>
      <style:text-properties style:font-name="Noto Sans" fo:font-size="8.8pt" fo:color="#1e293b"/>
    </style:style>
  </office:automatic-styles>

  <office:master-styles>
    <style:master-page style:name="Standard" style:page-layout-name="pm1">
      <style:footer>
        <text:p text:style-name="FooterP">OoTR Logic &amp; Telemetry Inspector Guide (Updated Calibrated Build)  ·  Page <text:page-number text:select-page="current"/> of <text:page-count/></text:p>
      </style:footer>
    </style:master-page>
  </office:master-styles>

  <office:body>
    <office:text>
      <text:p text:style-name="BannerTitle">OoTR Logic &amp; Telemetry Inspector</text:p>
      <text:p text:style-name="BannerSub">Standalone Live Memory Flight Recorder &amp; Randomizer Logic Debugger (Windows &amp; Linux — Calibrated Edition)</text:p>

      <text:p text:style-name="Callout">{bold_span("100% Read-Only & Safe:")} The Inspector runs as a standalone desktop window (never docks inside ImpShot/Longshot), reads live RAM without writing a single byte to game memory or save files, and streams a crash-safe {code_span(".jsonl")} log in the background while you play.</text:p>

      <text:p text:style-name="NewBox">{bold_span("What's New in This Build:")} (1) {bold_span("Fake Item Trap &amp; Transient String Isolation")} — Ice Traps / Fake Item Traps ({code_span("[TRAP]")}) and transient RAM UI/shop preview strings ({code_span("UI_MessageTargetActorName")}, {code_span("Shop_SelectItemName")}) are never counted as inventory additions. (2) {bold_span("Multi-Prize Minigame Auto-Win Logic")} ({code_span("[MINIGAME AUTO-WIN]")}) accounts for single-win chained rewards in Bombchu Bowling ({code_span("1st -> 2nd -> 10 Bombchus")}), Horseback Archery, and Ocarina Memory Game while still catching wrong-age collections. (3) {bold_span("Purchased vs. Vanilla Conflict Reporting &amp; Delayed Shop Payment")} ({code_span("[SHOP PAYMENT]")}) lists exact randomized items, actors, and vanilla wares/gates on every anomaly and report. (4) {bold_span("Incremental Auto-Scrolling Live Feed")}, {bold_span("Launch-Order Auto-Rebind")}, {bold_span("Save-Load Burst Suppression")} ({code_span("[SAVE LOAD SYNC]")}), and {bold_span("Two-Stage Pot Tracking")} ({code_span("[POTS SHATTERED]")}).</text:p>

      <text:p text:style-name="H2">1. Quick Start &amp; Setup</text:p>
      <text:p text:style-name="BulletP">• {bold_span("1) Launch the Standalone App (Zero Install, Any Order):")}</text:p>
      <text:p text:style-name="SubBulletP">– {bold_span("Windows:")} Double-click {code_span("OoTR-Logic-Debugger-windows-x64.exe")} (single-file executable; no Python needed).</text:p>
      <text:p text:style-name="SubBulletP">– {bold_span("Linux:")} Mark executable once ({code_span("chmod +x OoTR-Logic-Debugger-x86_64.AppImage")}) and launch it.</text:p>

      <text:p text:style-name="BulletP">• {bold_span("2) Automatic Connection & Save-Slot Binding:")}</text:p>
      <text:p text:style-name="SubBulletP">– You can open the Inspector either {bold_span("at the Title Screen")} or {bold_span("mid-game")}. As soon as you load into a save slot, the Inspector reads the active {code_span("seed_marker")} flag in RAM, automatically binds to your active {code_span("Merged_Zelda_Rando")} / seed folder, and syncs all previously completed checks via {code_span("[SAVE LOAD SYNC]")} with zero false alarms.</text:p>
      <text:p text:style-name="SubBulletP">– If your seed lives in a custom external folder not yet scanned, the status bar displays {code_span("SEED MISMATCH")} and pauses runtime anomaly checks until you click {bold_span("Seed Folder...")} to point at it.</text:p>

      <text:p text:style-name="BulletP">• {bold_span("3) Optional Manual Controls:")}</text:p>
      <text:p text:style-name="SubBulletP">– {bold_span("Game .nup...:")} Select your clean {code_span(".nup")} archive once so the Inspector indexes all 2,580+ world pots, crates, chests, and shop prices (required to see vanilla skipped pots/crates in the Nearby Radar).</text:p>
      <text:p text:style-name="SubBulletP">– {bold_span("Poll Rate & Pause:")} Default {code_span("250 ms")} is ideal; switch to {code_span("100 ms")} for rapid room testing or click {bold_span("Pause")} anytime to freeze tables while inspecting.</text:p>

      <text:p text:style-name="H2">2. Guide to the 5 Inspector Tabs</text:p>
      <table:table table:name="TabsTable" table:style-name="Tbl1">
        <table:table-column table:style-name="Tbl1.ColA"/>
        <table:table-column table:style-name="Tbl1.ColB"/>
        <table:table-header-rows>
          <table:table-row table:style-name="TrKeep">
            <table:table-cell table:style-name="ThCell"><text:p text:style-name="ThP">Tab</text:p></table:table-cell>
            <table:table-cell table:style-name="ThCell"><text:p text:style-name="ThP">What It Tracks &amp; How to Use It</text:p></table:table-cell>
          </table:table-row>
        </table:table-header-rows>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">{bold_span("1. Live Activity Feed")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">Incremental real-time timeline with a live {code_span("Events: N (latest HH:MM:SS)")} counter and tab-safe {bold_span("Auto-scroll")}. Logs {code_span("[POTS SHATTERED]")}, collected checks, {code_span("[VANILLA POTS/ROCKS]")}, {code_span("[SHOP PAYMENT]")} (delayed Rupee deductions correlated to the bought shelf), inventory deltas, {code_span("[SAVE LOAD SYNC]")}, and zone/age transitions. Click any row for full JSON.</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">{bold_span("2. Logic Anomalies & Seed Audit")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">Combines {bold_span("RUNTIME")} logic bugs (evaluated on the pre-collection tick) with {bold_span("STATIC")} seed audit warnings. Includes dedicated {bold_span("Purchased / Item")} and {bold_span("Vanilla Expected")} columns so shop &amp; check conflicts immediately show what you actually bought/received vs. what vanilla OoT expected on that slot (including {code_span("SoldOutGameData")} gates).</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">{bold_span("3. Nearby Pots, Crates & Actors Radar")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">Live 3D distance radar around Link (sorted nearest-first in meters). Distinguishes {code_span("RANDOMIZED")} checks from {code_span("VANILLA SKIP")} objects and shows the exact skip reason—such as {code_span("DropTable_Obj_Heart")} or {code_span("Drop_ResourceSupply_BeforeBoss")}.</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">{bold_span("4. Shops & Prices")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">Lists all 72 shop shelves &amp; business scrubs with both {bold_span("Planned / Purchased Item")} and {bold_span("Vanilla Expected")} ware, expected price ({code_span("PouchActorInfo")} / {code_span("SHOP_PRICE")} / {code_span("scrub_price")}), correlated {bold_span("Observed Paid")} Rupees (including post-dialogue deductions), and {code_span("SoldOutGameData")} gates (Dodongo's Cavern / Blue Fire).</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">{bold_span("5. Raw Flag Watch")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">Live viewer for non-check {code_span("bool")}, {code_span("bool64")}, {code_span("int")}, and {code_span("enum")} flags. Stand near an NPC or actor, click {bold_span("Pin Baseline Snapshot Now")}, perform the action in-game, and toggle {bold_span("Show Diff Since Pinned Baseline")} to isolate the exact flag hash and {code_span("GameDataList")} name.</text:p></table:table-cell>
        </table:table-row>
      </table:table>

      <text:p text:style-name="H2">3. Understanding Logic Anomaly &amp; Audit Codes</text:p>
      <table:table table:name="AnomaliesTable" table:style-name="Tbl2">
        <table:table-column table:style-name="Tbl2.ColA"/>
        <table:table-column table:style-name="Tbl2.ColB"/>
        <table:table-column table:style-name="Tbl2.ColC"/>
        <table:table-header-rows>
          <table:table-row table:style-name="TrKeep">
            <table:table-cell table:style-name="ThCell"><text:p text:style-name="ThP">Severity</text:p></table:table-cell>
            <table:table-cell table:style-name="ThCell"><text:p text:style-name="ThP">Code</text:p></table:table-cell>
            <table:table-cell table:style-name="ThCell"><text:p text:style-name="ThP">Meaning &amp; Dev Action</text:p></table:table-cell>
          </table:table-row>
        </table:table-header-rows>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP"><text:span text:style-name="CritSpan">CRITICAL</text:span></text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">{code_span("OUT_OF_LOGIC_COLLECTION")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">Collected/purchased a check while the solver marked it {code_span("blocked")} for your pre-collection inventory! Lists the actual item purchased/obtained vs. vanilla expected ware/gate (for example, a randomized shelf item bypassing a vanilla {code_span("SoldOutGameData")} gate).</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP"><text:span text:style-name="HighSpan">HIGH</text:span></text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">{code_span("WRONG_AGE_COLLECTION")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">Collected a check as Child or Adult when logic only predicted reachability as the other age.</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP"><text:span text:style-name="HighSpan">HIGH</text:span></text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">{code_span("WALLET_CAPACITY_BYPASS")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">Purchased a shop/scrub check priced above 200 Rupees while {code_span("Progressive Wallet = 0")}.</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP"><text:span text:style-name="HighSpan">HIGH</text:span></text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">{code_span("JUNK_UNMAPPED_LOGIC")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">Static audit warning: a real playable check (excluding {code_span("DreamWorld")} / {code_span("AFTER_GANONDORF")} filler) was generated with {code_span('logic: "junk"')} and no AP rule. Needs {code_span("KNOWN_CHEST_LOCATIONS")}, {code_span("LABEL_LOCATIONS")}, or {code_span("KNOWN_SOURCE_LOCATIONS")} mapping.</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP"><text:span text:style-name="MedSpan">MEDIUM</text:span></text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">{code_span("SHOP_PRICE_MISMATCH")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">Actual Rupees deducted (including delayed post-dialogue deductions, adjusted for Rupee-item rewards) differed from the expected price in seed metadata—showing both the purchased item and vanilla shelf ware.</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP"><text:span text:style-name="MedSpan">MEDIUM</text:span></text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">{code_span("UNKNOWN_LOGIC_COLLECTED")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCellAlt"><text:p text:style-name="TdP">Runtime counterpart of {code_span("JUNK_UNMAPPED_LOGIC")}: you collected a check in-game whose logic state evaluated to {code_span("unknown")} on an active matched seed.</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:style-name="TrKeep">
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP"><text:span text:style-name="MedSpan">MEDIUM</text:span></text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">{code_span("UNTRACKED_RANDOMIZED_CHECK")}</text:p></table:table-cell>
          <table:table-cell table:style-name="TdCell"><text:p text:style-name="TdP">A randomized check has no {code_span("collection")} flag in {code_span("tracking.json")} and cannot auto-track.</text:p></table:table-cell>
        </table:table-row>
      </table:table>

      <text:p text:style-name="H2">4. Sharing Bug Reports &amp; Session Logs with the Dev Team</text:p>
      <text:p text:style-name="BulletP">• {bold_span("+ Bookmark / Note:")} Click anytime while playing to stamp a custom note into the timeline with your current 3D coordinates, map, age, Rupees, and full inventory attached.</text:p>
      <text:p text:style-name="BulletP">• {bold_span("Copy Discord Summary:")} Copies a compact ({code_span("<2000")} char) YAML codeblock summarizing your seed ID, generator version, session counts, and caught anomalies (including {code_span("got='Item'")}, {code_span("vanilla='Expected'")}, and {code_span("paid=Xr")} tags)—ready to paste into Discord.</text:p>
      <text:p text:style-name="BulletP">• {bold_span("Export Report (.md):")} Saves a complete Markdown report containing full inventory snapshots at the exact moment of every anomaly, purchased vs. vanilla shop tables, static audit warnings, and recent timeline events.</text:p>
      <text:p text:style-name="BulletP">• {bold_span("Logs Folder (Crash-Safe Flight Recorder):")} Every session automatically appends events to a {code_span("session_YYYYMMDD_HHMMSS.jsonl")} file so zero data is lost even if the game closes:</text:p>
      <text:p text:style-name="SubBulletP">– {bold_span("Windows:")} {code_span(win_log_path)}</text:p>
      <text:p text:style-name="SubBulletP">– {bold_span("Linux:")} {code_span("~/.local/share/ootr-logic-debugger/logs")}</text:p>

      <text:p text:style-name="WarnBox">{bold_span("Tips on Pots & Older Seeds:")} (1) Breaking a randomized pot logs {code_span("[POTS SHATTERED]")} first; the check counter increments when you pick up the spawned item! Unshuffled heart/ammo supply pots show as {code_span("VANILLA SKIP")} in {bold_span("Tab 3 (Nearby Radar)")}. (2) On older pre-{code_span("0.12.28")} seeds, whole-dungeon {code_span('logic: "area"')} pots/hearts may show as {code_span("partial")} when at least one check in that dungeon is open; {code_span("0.12.28+")} maps them per-room.</text:p>
    </office:text>
  </office:body>
</office:document>
"""


def main() -> None:
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ootr_dbg_pdf_") as tmp:
        tmp_dir = Path(tmp)
        fodt_path = tmp_dir / "OoTR-Logic-Debugger-Guide.fodt"
        fodt_path.write_text(build_fodt(), encoding="utf-8")
        lo_prof = tmp_dir / "lo_prof"
        subprocess.run(
            [
                "soffice",
                "--headless",
                f"-env:UserInstallation=file://{lo_prof}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(tmp_dir),
                str(fodt_path),
            ],
            check=True,
        )
        built_pdf = tmp_dir / "OoTR-Logic-Debugger-Guide.pdf"
        tmp_dest = OUT_PDF.parent / ".OoTR-Logic-Debugger-Guide.pdf.tmp"
        shutil.copy2(built_pdf, tmp_dest)
        tmp_dest.replace(OUT_PDF)
    print(f"Built PDF manual: {OUT_PDF} ({OUT_PDF.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
