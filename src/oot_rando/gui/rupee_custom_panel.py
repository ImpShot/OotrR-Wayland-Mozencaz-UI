import re
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from PIL import Image, ImageTk, ImageDraw, ImageFont, ImageOps
import oot_rando.tracker.icon_extract as icon_ext
from oot_rando.patching.item_replacements import CUSTOM_RUPEE_TARGETS

RUPEE_REPLACEMENT_ITEMS = list(CUSTOM_RUPEE_TARGETS)

_ITEM_RE = re.compile(r'^(?P<base>.+?)\s*\((?P<qty>\d+)\)$')


def _group_items_by_family(items: list[str]) -> list[tuple[str, list[tuple[str, str]]]]:
    """Group items into [(family_label, [(full_item_name, short_qty_label), ...]), ...] ordered by quantity."""
    families: dict[str, list[tuple[int, str, str]]] = {}
    order: list[str] = []
    for item in items:
        m = _ITEM_RE.match(item.strip())
        if m:
            raw_base = m.group('base').strip()
            family = 'Rupees' if raw_base in ('Rupee', 'Rupees') else raw_base
            qty = int(m.group('qty'))
            short = str(qty)
        else:
            family = item.strip()
            qty = 0
            short = item.strip()
        if family not in families:
            families[family] = []
            order.append(family)
        families[family].append((qty, item, short))
    grouped: list[tuple[str, list[tuple[str, str]]]] = []
    for fam in order:
        entries = sorted(families[fam], key=lambda x: x[0])
        grouped.append((fam, [(full, short) for _, full, short in entries]))
    return grouped


class RupeeCustomPanel(ttk.Frame):
    def __init__(self, parent, rupee_types=None, item_pool=RUPEE_REPLACEMENT_ITEMS):
        super().__init__(parent)
        column_types = ['Rupee (1)', 'Rupees (5)', 'Rupees (20)', 'Rupees (50)']
        rupee_types = rupee_types or column_types
        self.rupee_types = [t for t in rupee_types if t in column_types]
        self.item_pool = list(item_pool)
        self._icon_refs = []
        self._chip_icons = {}  # (item, type) -> {'active': PhotoImage, 'inactive': PhotoImage}
        self.rupee_colors = {
            'Rupee (1)': ('#2ecc40', '#1e824c', '#145a32'),
            'Rupees (5)': ('#3498db', '#21618c', '#154360'),
            'Rupees (20)': ('#e74c3c', '#922b21', '#641e16'),
            'Rupees (50)': ('#9b59b6', '#6c3483', '#4a235a'),
        }

        self.main_container = ttk.Frame(self)
        self.main_container.pack(fill='x', expand=True)
        self.scrollable_frame = self.main_container

        self._vars = {}  # (item, type) -> BooleanVar
        self._chips = {}  # (item, type) -> tk.Label
        self._selection_order = {}
        self._extra_selections = {}
        self._empty_rupee_types = set()
        self.canvases = {}

        self._build_grid()
        self.grid_remove()

    def _build_grid(self):
        bg_color = ttk.Style().lookup('TFrame', 'background') or '#faf7f0'
        self.scrollable_frame.columnconfigure(0, weight=0, minsize=105)
        for col_idx in range(len(self.rupee_types)):
            self.scrollable_frame.columnconfigure(col_idx + 1, weight=1, uniform='rupee_col')

        # Header Row
        ttk.Label(
            self.scrollable_frame,
            text="Replacement Item",
            font=('tahoma', 9, 'bold'),
        ).grid(row=0, column=0, sticky='w', padx=(6, 8), pady=(4, 6))

        for i, t in enumerate(self.rupee_types):
            header_frame = ttk.Frame(self.scrollable_frame)
            header_frame.grid(row=0, column=i + 1, sticky='nsew', padx=3, pady=(4, 6))
            header_frame.columnconfigure(0, weight=1)

            if t in self.rupee_colors:
                canvas = tk.Canvas(header_frame, width=30, height=30, bg=bg_color, highlightthickness=0, bd=0)
                canvas.grid(row=0, column=0)
                self.canvases[t] = canvas
                self._draw_rupee_gem(canvas, t)
                canvas.bind('<Enter>', lambda e, name=t: self._show_tooltip(e, name))
                canvas.bind('<Leave>', lambda e: self._hide_tooltip())
            else:
                lbl = ttk.Label(header_frame, text=t, anchor='center', font=('tahoma', 8, 'bold'))
                lbl.grid(row=0, column=0, sticky='ew')

        ttk.Separator(self.scrollable_frame, orient='horizontal').grid(
            row=1, column=0, columnspan=len(self.rupee_types) + 1, sticky='ew', padx=4, pady=(0, 3)
        )

        # Grouped Horizontal Quantity Chip Rows
        grouped_rows = _group_items_by_family(self.item_pool)
        for idx, (family_label, entries) in enumerate(grouped_rows):
            grid_row = idx + 2
            ttk.Label(
                self.scrollable_frame,
                text=family_label,
                font=('tahoma', 9),
            ).grid(row=grid_row, column=0, sticky='w', padx=(6, 8), pady=3)

            for col_idx, t in enumerate(self.rupee_types):
                cell = ttk.Frame(self.scrollable_frame)
                cell.grid(row=grid_row, column=col_idx + 1, sticky='ew', padx=3, pady=2)
                inner = ttk.Frame(cell)
                inner.pack(anchor='center')

                chunks = [entries[k:k + 3] for k in range(0, len(entries), 3)]
                for chunk in chunks:
                    sub_row = ttk.Frame(inner)
                    sub_row.pack(anchor='center')
                    for full_item, short_qty in chunk:
                        var = tk.BooleanVar(value=False)
                        self._vars[(full_item, t)] = var

                        chip = tk.Label(
                            sub_row,
                            text=short_qty,
                            width=max(2, len(short_qty) + 1),
                            pady=2,
                            padx=2,
                            relief='solid',
                            borderwidth=1,
                            font=('tahoma', 8),
                            cursor='hand2'
                        )
                        chip.pack(side='left', padx=1, pady=1)
                        self._chips[(full_item, t)] = chip

                        chip.bind('<Button-1>', lambda e, f=full_item, ty=t: self._toggle_chip(f, ty))
                        self._update_chip_style(full_item, t)

    def _toggle_chip(self, item, t):
        var = self._vars.get((item, t))
        if var:
            var.set(not var.get())
            selected = self._selection_order.setdefault(t, [])
            if var.get():
                if item not in selected:
                    selected.append(item)
            elif item in selected:
                selected.remove(item)
            self._update_chip_style(item, t)

    def _update_chip_style(self, item, t):
        chip = self._chips.get((item, t))
        var = self._vars.get((item, t))
        if not chip or not var:
            return

        icons = self._chip_icons.get((item, t))
        if icons:
            panel_bg = ttk.Style().lookup('TFrame', 'background') or '#faf7f0'
            photo = icons['active'] if var.get() else icons['inactive']
            chip.config(image=photo, text='', width=24, height=24, bg=panel_bg, relief='flat', borderwidth=0, highlightthickness=0)
        else:
            # Fallback to text-only style
            m = _ITEM_RE.match(item.strip())
            short_qty = m.group('qty') if m else item.split('(')[0].strip()
            
            if var.get():
                color_info = self.rupee_colors.get(t)
                if color_info:
                    bg_color = color_info[1] # middle color
                    fg_color = '#ffffff'
                else:
                    bg_color = '#ebe4d3'
                    fg_color = '#3b3326'
                chip.config(bg=bg_color, fg=fg_color, font=('tahoma', 8, 'bold'), text=short_qty)
            else:
                chip.config(bg='#ebe4d3', fg='#3b3326', font=('tahoma', 8, 'normal'), text=short_qty)

    def load_rupee_icons(self, nup):
        if not nup:
            return
        from oot_rando.formats.inspect_nup import Nup
        opened = isinstance(nup, (str, Path))
        if opened:
            nup_path = Path(nup)
            if not nup_path.is_file():
                return
            try:
                archive = Nup(nup_path)
            except (OSError, ValueError):
                return
        else:
            archive = nup

        try:
            self._icon_refs.clear()
            self._chip_icons.clear()
            # Header Rupee Icons
            mapping = {
                'Rupee (1)': '0/romfs/UI/Tex/Icon/Obj_Rupee_Green.bntx.zs',
                'Rupees (5)': '0/romfs/UI/Tex/Icon/Obj_Rupee_Blue.bntx.zs',
                'Rupees (20)': '0/romfs/UI/Tex/Icon/Obj_Rupee_Red.bntx.zs',
                'Rupees (50)': '0/romfs/UI/Tex/Icon/Obj_Rupee_Purple.bntx.zs',
            }
            for t in self.rupee_types:
                if t not in mapping or t not in self.canvases:
                    continue
                try:
                    raw = archive.read(mapping[t])
                    img = icon_ext.decode_icon_bytes(raw)
                    img = img.resize((30, 30), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(img)
                    self._icon_refs.append(photo)
                    canvas = self.canvases[t]
                    canvas.config(width=30, height=30)
                    canvas.delete('all')
                    canvas.create_image(15, 15, image=photo)
                except Exception:
                    pass

            # Item Replacement Icons
            item_icon_map = {
                'Rupee (1)': [('Obj_Rupee_Green', 'Item_Rupee_Green')],
                'Rupees (5)': [('Obj_Rupee_Blue',)],
                'Rupees (20)': [('Obj_Rupee_Red',)],
                'Rupees (50)': [('Obj_Rupee_Purple',)],
                'Rupees (200)': [('Obj_Rupee_Gold',)],
                'Deku Stick (1)': [('Item_DekuStick', 'Obj_DekuStick', 'Item_DekuStickBundle_Small')],
                'Deku Nuts (5)': [('Item_DekuNut', 'Obj_DekuNut')],
                'Bombs (5)': [('Item_Bomb', 'Obj_Bomb', 'Item_BombBundle_Small')],
                'Bombchus (5)': [('Item_Bombchu', 'Obj_Bombchu', 'Item_BombchuBundle_Small')],
                'Bombchus (10)': [('Item_Bombchu', 'Obj_Bombchu', 'Item_BombchuBundle_Small')],
                'Arrows (5)': [('Obj_ArrowBundle_Small', 'Item_Arrow_Normal')],
                'Arrows (10)': [('Obj_ArrowBundle_Medium', 'Item_Arrow_Normal')],
                'Arrows (30)': [('Obj_ArrowBundle_Large', 'Item_Arrow_Normal')],
                'Deku Seeds (30)': [('Item_DekuSeed', 'Obj_DekuSeed')],
            }

            for item_name in self.item_pool:
                candidates = item_icon_map.get(item_name)
                if not candidates:
                    continue

                for (item_in_vars, t_in_vars) in self._vars.keys():
                    if item_in_vars != item_name:
                        continue

                    success = False
                    for cand_group in candidates:
                        for c in cand_group:
                            try:
                                path = f'0/romfs/UI/Tex/Icon/{c}.bntx.zs'
                                raw = archive.read(path)
                                img = icon_ext.decode_icon_bytes(raw)
                                img = img.resize((24, 24), Image.Resampling.LANCZOS)

                                # Create active icon with bold black bottom-centered quantity
                                active_img = img.convert('RGBA')
                                m = _ITEM_RE.match(item_name.strip())
                                qty_str = '' if item_name.startswith('Rupee') else (m.group('qty') if m else '')

                                def _stamp_qty(target_img, text):
                                    if not text:
                                        return
                                    d = ImageDraw.Draw(target_img)
                                    try:
                                        fnt = ImageFont.truetype('tahomabd.ttf', 10)
                                    except Exception:
                                        try:
                                            fnt = ImageFont.truetype('arialbd.ttf', 10)
                                        except Exception:
                                            fnt = ImageFont.load_default()
                                    w, h = target_img.size
                                    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=fnt, stroke_width=1)
                                    tw, th = x1 - x0, y1 - y0
                                    tx = (w - tw) // 2 - x0
                                    ty = h - th - 1 - y0
                                    d.text((tx, ty), text, font=fnt, fill=(25, 22, 18, 255), stroke_width=1, stroke_fill=(250, 247, 240, 240))

                                _stamp_qty(active_img, qty_str)

                                # Create inactive icon (preserve exact original alpha transparency)
                                rgba_src = img.convert('RGBA')
                                _, _, _, orig_a = rgba_src.split()
                                inactive_img = ImageOps.grayscale(rgba_src).convert('RGBA')
                                inactive_img.putalpha(orig_a.point(lambda i: int(i * 0.45)))
                                _stamp_qty(inactive_img, qty_str)

                                self._chip_icons[(item_name, t_in_vars)] = {
                                    'active': ImageTk.PhotoImage(active_img),
                                    'inactive': ImageTk.PhotoImage(inactive_img)
                                }
                                self._icon_refs.append(self._chip_icons[(item_name, t_in_vars)]['active'])
                                self._icon_refs.append(self._chip_icons[(item_name, t_in_vars)]['inactive'])
                                success = True
                                break
                            except Exception:
                                continue
                        if success:
                            break

            # Ensure all icons are loaded immediately on startup
            for (item_name, t) in self._vars.keys():
                self._update_chip_style(item_name, t)
        finally:
            if opened and getattr(archive, 'stream', None) is not None:
                archive.stream.close()

    def _draw_rupee_gem(self, canvas, name):
        fill, inner, outline = self.rupee_colors[name]
        pts = [13, 0, 25, 7, 25, 23, 13, 30, 1, 23, 1, 7]
        canvas.create_polygon(pts, fill=fill, outline=outline, width=1)
        inner_pts = [13, 5, 23, 9, 23, 21, 13, 25, 3, 21, 3, 9]
        canvas.create_polygon(inner_pts, fill=inner, outline=outline, width=1)

    def _show_tooltip(self, event, text):
        self._hide_tooltip()
        tooltip = tk.Toplevel(self)
        tooltip.wm_overrideredirect(True)
        tooltip.wm_attributes('-alpha', 0.9)
        label = tk.Label(tooltip, text=text, background='#ffffe1', relief='solid', borderwidth=1, font=('tahoma', '8', 'normal'))
        label.pack()
        x, y = self.winfo_pointerx() + 10, self.winfo_pointery() + 10
        tooltip.wm_geometry(f'+{x}+{y}')
        self._current_tooltip = tooltip

    def _hide_tooltip(self):
        if hasattr(self, '_current_tooltip'):
            try:
                self._current_tooltip.destroy()
            except Exception:
                pass
            del self._current_tooltip

    def set_visible(self, visible):
        if visible:
            self.grid()
        else:
            self.grid_remove()

    def get_values(self) -> dict[str, list[str]]:
        results = {}
        for t in self.rupee_types:
            extras = set(self._extra_selections.get(t, []))
            selected = [
                item for item in self._selection_order.get(t, [])
                if (item in extras or self._vars.get((item, t), tk.BooleanVar(value=False)).get())
            ]
            selected.extend(item for item in self.item_pool
                            if self._vars[(item, t)].get() and item not in selected)
            selected.extend(item for item in self._extra_selections.get(t, []) if item not in selected)
            if selected or t in self._empty_rupee_types:
                results[t] = selected
        return results

    def get_settings(self) -> dict[str, list[str]]:
        return self.get_values()

    def apply_settings(self, values: dict[str, list[str]] | None):
        self.set_values(values or {})

    def set_values(self, values: dict[str, list[str]]):
        for t, items in values.items():
            if (t not in self.rupee_types or not isinstance(items, list)
                    or any(not isinstance(item, str) or not item for item in items)
                    or len(items) != len(set(items))):
                raise ValueError(f'Unsupported custom rupee selection for {t!r}: {items!r}.')
        self._selection_order = {t: list(items) for t, items in values.items()}
        self._extra_selections = {
            t: [item for item in items if item not in self.item_pool]
            for t, items in values.items()
        }
        self._empty_rupee_types = {t for t, items in values.items() if not items}
        for item, t in self._vars.keys():
            self._vars[(item, t)].set(item in values.get(t, []))
            self._update_chip_style(item, t)
