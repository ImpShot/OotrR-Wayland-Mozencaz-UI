"""Compact OoT file-select style save summary card with real game item icons."""
import base64
import io
import math
from pathlib import Path
try:
    import tkinter as tk
except ImportError:
    tk = None

from oot_rando.paths import resource, state_dir
from oot_rando.tracker import game_overlay  # noqa: F401
from oot_rando.tracker.party_save_data import (  # noqa: F401
    STONES, MEDALLIONS, SONGS_TOP, SONGS_WARP, SONGS_EXTRA,
    _STONE_TOKEN_MAP, _MEDALLION_TOKEN_MAP, _SONG_TOKEN_MAP,
    _SONG_ICON_TOKENS, _SAVE_SUMMARY_CACHE, _apply_string_snapshot_items,
    _list_party_saves, _sibling_save_mtime_ns, _snapshot_progress_score,
    _select_party_save, _load_tracking_metadata, _build_grid_and_badges,
    _empty_summary, clear_save_summary_cache, _load_seed_manifest,
    summarize_party_save, build_party_summary_from_counts,
    save_party_card_snapshot, load_party_card_snapshot,
    reconcile_party_card_summary,
)


def _load_tk_icon(icon_path: Path, size: int, owned: bool):
    """Load a cached game icon PNG resized cleanly, desaturated & dimmed when unowned."""
    try:
        from PIL import Image, ImageEnhance
        img = Image.open(icon_path).convert("RGBA")
        img.thumbnail((size, size), Image.LANCZOS)
        if not owned:
            r, g, b, a = img.split()
            gray = Image.merge("RGB", (r, g, b)).convert("L")
            gray = ImageEnhance.Brightness(gray).enhance(0.50)
            alpha = a.point(lambda px: int(px * 0.36))
            img = Image.merge("RGBA", (gray, gray, gray, alpha))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return tk.PhotoImage(data=base64.b64encode(buf.getvalue()).decode("ascii"))
    except Exception:
        try:
            raw = tk.PhotoImage(file=str(icon_path))
            factor = max(1, raw.width() // size)
            return raw.subsample(factor, factor) if factor > 1 else raw
        except Exception:
            return None


def _is_dark_hex(hex_col: str) -> bool:
    s = str(hex_col or "").lstrip("#")
    if len(s) != 6:
        return False
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        return (0.299 * r + 0.587 * g + 0.114 * b) < 128
    except ValueError:
        return False


def _icon_search_dirs(icon_dir=None):
    dirs = []
    if icon_dir:
        dirs.append(Path(icon_dir))
    for cand in (
        state_dir() / "icons",
        resource("gui", "icons"),
        Path(__file__).resolve().parent / "icons",
        Path(__file__).resolve().parent.parent / "assets" / "icons",
        Path(__file__).resolve().parent.parent / "tracker" / "icons",
    ):
        if cand and cand not in dirs:
            dirs.append(cand)
    return dirs


def render_party_save_card(parent, summary, colors, icon_dir=None):
    bg = colors.get("panel_bg", "#f7f3e8")
    card_bg = colors.get("card_bg", "#fffdf7")
    line = colors.get("line", "#d7cfb8")
    ink = colors.get("ink", "#2b261d")
    muted = colors.get("muted", "#736a58")
    dark = _is_dark_hex(bg)

    slot_bg = "#252932" if dark else "#f2ede0"
    slot_border = "#3d4452" if dark else "#d4cbb4"
    unowned_fill = "#2d323d" if dark else "#ebe5d5"
    unowned_outline = "#485060" if dark else "#c2b89f"
    unowned_ink = "#7c8596" if dark else "#8c826e"
    sep_col = "#363c48" if dark else line
    ring_guide = "#3a404d" if dark else "#ded6c1"

    W, H = 844, 206
    canvas = tk.Canvas(
        parent,
        width=W,
        height=H,
        background=bg,
        highlightthickness=1,
        highlightbackground=line,
        borderwidth=0,
    )
    canvas.pack(anchor="w", pady=(6, 0))

    icon_cache = {}
    search_dirs = _icon_search_dirs(icon_dir)

    def _resolve_icon_file(token):
        if not token:
            return None
        tok = str(token)
        candidates = [tok] if tok.lower().endswith(".png") else [tok + ".png", tok]
        for base in search_dirs:
            if not base.is_dir():
                continue
            for name in candidates:
                p = base / name
                if p.is_file():
                    return p
        return None

    def get_icon(token, owned=True, size=24):
        key = (token, bool(owned), int(size))
        if key in icon_cache:
            return icon_cache[key]
        icon_file = _resolve_icon_file(token)
        img = _load_tk_icon(icon_file, size=size, owned=bool(owned)) if icon_file else None
        icon_cache[key] = img
        return img

    canvas._icon_cache = icon_cache

    if not summary or not summary.get("started"):
        canvas.create_text(
            24,
            H // 2,
            text="No save file detected yet — start a new game in the port and save.",
            anchor="w",
            fill=muted,
            font=("TkDefaultFont", 10, "italic"),
        )
        return canvas

    # =========================================================================
    # COLUMN 1: VITAL STATS (x = 0 .. 110)
    # =========================================================================
    done = int(summary.get("done", 0))
    total = int(summary.get("total", 0))
    chk_txt = f"{done}/{total}" if total > 0 else "—"
    hearts_val = int(summary.get("hearts", 3))
    skulls_val = int(summary.get("skulltulas", 0))
    rupee_val = int(summary.get("rupees", 0))
    rupee_owned = rupee_val > 0
    skull_owned = skulls_val > 0

    canvas.create_text(16, 16, text="PROGRESS", anchor="w", fill=muted, font=("TkDefaultFont", 7, "bold"))

    # Row 1: Hearts (y = 42)
    canvas.create_text(24, 42, text="♥", anchor="center", fill="#d13b47", font=("TkDefaultFont", 12, "bold"))
    canvas.create_text(40, 42, text=str(hearts_val), anchor="w", fill="#d13b47", font=("TkDefaultFont", 10, "bold"))

    # Row 2: Gold Skulltulas (y = 74)
    skull_img = get_icon("Item_Token_Gold", skull_owned, size=18)
    if skull_img is not None:
        canvas.create_image(24, 74, image=skull_img)
    else:
        canvas.create_text(24, 74, text="☠", anchor="center", fill="#c49421" if skull_owned else unowned_ink, font=("TkDefaultFont", 11, "bold"))
    canvas.create_text(
        40, 74, text=str(skulls_val), anchor="w",
        fill="#c49421" if skull_owned else unowned_ink,
        font=("TkDefaultFont", 10, "bold" if skull_owned else "normal"),
    )

    # Row 3: Rupees (y = 106)
    rupee_img = (
        get_icon("Obj_Rupee_Green", rupee_owned, size=18)
        or get_icon("Item_Rupee_Green", rupee_owned, size=18)
        or get_icon("Rupee", rupee_owned, size=18)
    )
    if rupee_img is not None:
        canvas.create_image(24, 106, image=rupee_img)
    else:
        gem_pts = [24, 98, 29, 103, 27, 113, 21, 113, 19, 103]
        canvas.create_polygon(
            gem_pts,
            fill="#2e9b5c" if rupee_owned else unowned_fill,
            outline="#1e6b3f" if rupee_owned else unowned_outline,
            width=1.2,
        )
    canvas.create_text(
        40, 106, text=str(rupee_val), anchor="w",
        fill="#2e9b5c" if rupee_owned else unowned_ink,
        font=("TkDefaultFont", 10, "bold" if rupee_owned else "normal"),
    )

    # Row 4: Checks (y = 138)
    canvas.create_text(24, 138, text="✓", anchor="center", fill=ink, font=("TkDefaultFont", 10, "bold"))
    canvas.create_text(40, 138, text=chk_txt, anchor="w", fill=ink, font=("TkDefaultFont", 9, "bold"))

    # Bottom: Save Slot Badge (y = 164 .. 188)
    canvas.create_rectangle(14, 164, 96, 188, fill=slot_bg, outline=slot_border, width=1)
    canvas.create_text(55, 176, text=str(summary.get("slot", "New File")), anchor="center", fill=muted, font=("TkDefaultFont", 8, "bold"))

    canvas.create_line(110, 14, 110, H - 14, fill=sep_col)

    # =========================================================================
    # COLUMN 2: MEDALLION RING & SPIRITUAL STONES (x = 110 .. 250, cx = 180)
    # =========================================================================
    cx = 180
    canvas.create_text(cx, 16, text="QUEST STATUS", anchor="center", fill=muted, font=("TkDefaultFont", 7, "bold"))

    # Medallion Ring (cy = 82, r = 40 -> outer bounds y = 30 .. 134, x = 128 .. 232)
    cy, ring_r = 82, 40
    canvas.create_oval(cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r, outline=ring_guide, width=1.2)
    for idx, med in enumerate(summary.get("medallions") or []):
        angle = math.radians(-90 + idx * 60)
        mx = cx + ring_r * math.cos(angle)
        my = cy + ring_r * math.sin(angle)
        owned = bool(med.get("owned"))
        m_item = med.get("item") or ""
        m_icon = (
            get_icon(med.get("icon"), owned, size=22)
            or get_icon(m_item.replace(" ", "_"), owned, size=22)
            or get_icon("Item_" + m_item.replace(" ", "_"), owned, size=22)
        )
        if m_icon is not None:
            canvas.create_image(mx, my, image=m_icon)
        else:
            fill = med["colour"] if owned else unowned_fill
            outline = med.get("border", med["colour"]) if owned else unowned_outline
            canvas.create_oval(mx - 12, my - 12, mx + 12, my + 12, fill=fill, outline=outline, width=1.6)
            if owned:
                canvas.create_oval(mx - 9, my - 9, mx + 9, my + 9, outline="#ffffff", width=0.8)
            canvas.create_text(mx, my, text=med["abbr"], fill="#ffffff" if owned else unowned_ink, font=("TkDefaultFont", 7, "bold"))

    # Subtle separator between Medallion ring and Spiritual Stones
    canvas.create_line(132, 144, 228, 144, fill=ring_guide)

    # 3 Spiritual Stones cleanly centered below the ring (y = 170)
    stone_xs = [142, 180, 218]
    sy = 170
    for sx, st in zip(stone_xs, summary.get("stones") or []):
        owned = bool(st.get("owned"))
        s_item = st.get("item") or ""
        s_icon = (
            get_icon(st.get("icon"), owned, size=22)
            or get_icon(s_item.replace(" ", "_"), owned, size=22)
            or get_icon("Item_" + s_item.replace(" ", "_"), owned, size=22)
        )
        if s_icon is not None:
            canvas.create_image(sx, sy, image=s_icon)
        else:
            fill = st["colour"] if owned else unowned_fill
            outline = st.get("border", st["colour"]) if owned else unowned_outline
            pts = [sx, sy - 12, sx + 11, sy - 2, sx + 7, sy + 11, sx - 7, sy + 11, sx - 11, sy - 2]
            canvas.create_polygon(pts, fill=fill, outline=outline, width=1.5)
            canvas.create_text(sx, sy + 1, text=st["abbr"], fill="#ffffff" if owned else unowned_ink, font=("TkDefaultFont", 7, "bold"))

    canvas.create_line(250, 14, 250, H - 14, fill=sep_col)

    # =========================================================================
    # COLUMN 3: 3x9 INVENTORY GRID & OCARINA SONGS (x = 250 .. 614)
    # =========================================================================
    grid_x0, grid_y0 = 266, 14
    cell_box = 32
    cell_pitch = 37
    for r_idx, row in enumerate(summary.get("items") or []):
        for c_idx, cell in enumerate(row):
            x = grid_x0 + c_idx * cell_pitch
            y = grid_y0 + r_idx * cell_pitch
            owned = cell.get("state") == "owned"
            box_fill = card_bg if owned else slot_bg
            box_out = cell.get("colour", line) if owned else slot_border
            canvas.create_rectangle(x, y, x + cell_box, y + cell_box, fill=box_fill, outline=box_out, width=1.5 if owned else 1)
            img = get_icon(cell.get("icon"), owned, size=24)
            if img is not None:
                canvas.create_image(x + cell_box // 2, y + cell_box // 2, image=img)
                lvl = int(cell.get("level", 0))
                if lvl > 1:
                    bx2, by2 = x + cell_box - 1, y + cell_box - 1
                    canvas.create_rectangle(bx2 - 10, by2 - 10, bx2, by2, fill=cell.get("colour", ink), outline="")
                    canvas.create_text(bx2 - 5, by2 - 5, text=str(lvl), anchor="center", fill="#ffffff", font=("TkDefaultFont", 7, "bold"))
            else:
                canvas.create_text(
                    x + cell_box // 2,
                    y + cell_box // 2,
                    text=cell.get("abbr", ""),
                    fill=box_out if owned else unowned_ink,
                    font=("TkDefaultFont", 8, "bold" if owned else "normal"),
                )

    # Horizontal divider separating Inventory Grid and Songs
    canvas.create_line(266, 130, 598, 130, fill=sep_col)

    # 2 rows of 6 Song PNG icons + Scarecrow Song PNG on right
    song_x0 = 278
    song_pitch = 50
    for s_row_idx, s_row in enumerate((summary.get("songs_top") or [], summary.get("songs_warp") or [])):
        sy_row = 149 + s_row_idx * 30
        for idx, song in enumerate(s_row):
            sx = song_x0 + idx * song_pitch
            owned = bool(song.get("owned"))
            col = song["colour"] if owned else unowned_ink
            song_name = song.get("item", "")
            token = _SONG_ICON_TOKENS.get(song_name) or _SONG_ICON_TOKENS.get(song_name.replace(chr(39), ""))
            icon_img = get_icon(token, owned=owned, size=24) if token else None
            if icon_img is not None:
                canvas.create_image(sx, sy_row, image=icon_img, anchor="center")
            else:
                canvas.create_oval(sx - 11, sy_row - 11, sx + 11, sy_row + 11, fill=card_bg if owned else slot_bg, outline=col if owned else slot_border, width=1.4 if owned else 1)
                canvas.create_text(sx, sy_row, text=song.get("abbr", ""), fill=col, font=("TkDefaultFont", 7, "bold" if owned else "normal"))

    extra_songs = summary.get("songs_extra") or []
    for idx, song in enumerate(extra_songs):
        sx = 582 + idx * 28
        sy_ex = 164
        owned = bool(song.get("owned"))
        col = song["colour"] if owned else unowned_ink
        ex_tok = "Song_Scarecrow" 
        ex_img = get_icon(ex_tok, owned=owned, size=24)
        if ex_img is not None:
            canvas.create_image(sx, sy_ex, image=ex_img, anchor="center")
        else:
            canvas.create_oval(sx - 11, sy_ex - 11, sx + 11, sy_ex + 11, fill=card_bg if owned else slot_bg, outline=col if owned else slot_border, width=1.4 if owned else 1)
            canvas.create_text(sx, sy_ex, text=song.get("abbr", "Sc"), fill=col, font=("TkDefaultFont", 7, "bold" if owned else "normal"))

    canvas.create_line(614, 14, 614, H - 14, fill=sep_col)

    # =========================================================================
    # COLUMN 4: BOTTLES (1 ROW OF 5) & KEY UPGRADES (x = 614 .. 844)
    # =========================================================================
    rx0 = 628
    bottles_list = summary.get("bottles") or []
    b_owned_cnt = sum(1 for b in bottles_list if b.get("owned"))
    canvas.create_text(rx0, 16, text=f"BOTTLES ({b_owned_cnt}/5)", anchor="w", fill=muted, font=("TkDefaultFont", 7, "bold"))

    b_w, b_h, b_gap = 36, 48, 5
    for b_idx, b in enumerate(bottles_list):
        bx = rx0 + b_idx * (b_w + b_gap)
        by = 30
        owned = bool(b.get("owned"))
        b_out = "#a9814a" if owned else slot_border
        canvas.create_rectangle(bx, by, bx + b_w, by + b_h, fill=card_bg if owned else slot_bg, outline=b_out, width=1.5 if owned else 1)
        b_img = get_icon(b.get("icon"), owned, size=22)
        if b_img is not None:
            canvas.create_image(bx + b_w // 2, by + 16, image=b_img)
            canvas.create_text(bx + b_w // 2, by + 38, text=b["slot"], fill="#a9814a" if owned else unowned_ink, font=("TkDefaultFont", 7, "bold" if owned else "normal"))
        else:
            canvas.create_text(bx + b_w // 2, by + b_h // 2, text=b["slot"], fill="#a9814a" if owned else unowned_ink, font=("TkDefaultFont", 8, "bold" if owned else "normal"))

    canvas.create_line(rx0, 92, 828, 92, fill=sep_col)

    canvas.create_text(rx0, 106, text="UPGRADES", anchor="w", fill=muted, font=("TkDefaultFont", 7, "bold"))
    q_w, q_h, q_gx, q_gy = 97, 34, 6, 8
    for q_idx, q in enumerate(summary.get("quest_items") or []):
        qx = rx0 + (q_idx % 2) * (q_w + q_gx)
        qy = 118 + (q_idx // 2) * (q_h + q_gy)
        lvl = int(q.get("level", 0))
        owned = lvl > 0
        q_col = q.get("colour", ink) if owned else unowned_ink
        q_out = q.get("colour", line) if owned else slot_border
        canvas.create_rectangle(qx, qy, qx + q_w, qy + q_h, fill=card_bg if owned else slot_bg, outline=q_out, width=1.4 if owned else 1)
        q_img = get_icon(q.get("icon"), owned, size=20)
        txt_x = qx + 8
        if q_img is not None:
            canvas.create_image(qx + 15, qy + q_h // 2, image=q_img)
            txt_x = qx + 29
        lbl = f"{q['label']} {lvl}/{q.get('max', 1)}" if q.get("max", 1) > 1 else q["label"]
        canvas.create_text(txt_x, qy + q_h // 2, text=lbl, anchor="w", fill=q_col, font=("TkDefaultFont", 7, "bold" if owned else "normal"))

    return canvas
