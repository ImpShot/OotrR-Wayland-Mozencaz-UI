"""The tracker's Map tab: every check of one area as a coloured square at its place in the world.

What to draw comes from ``tracker/map_model.py`` (statuses, colours, shapes, grouping, view);
this module only draws it and turns clicks into tracker actions:

* hover: name and status of the check(s) under the pointer, and the item noted there;
* click: tick / untick a check by hand (a marker of several checks opens a menu);
* the card's note button: write a note for a check (an item seen there…), or clear it;
* drag: move the map; wheel: zoom where the pointer is; Fit: show the whole area again.

Pin editor (for the team, started with ``OOTRR_MAP_EDITOR=1``): an "Edit pins" switch shows every
check as its own square; drag one to move it, right-click to reset it, put it on another floor or
hide it. A check listed beside the map (no place in the game) can be dragged from the list onto
the map, or right-clicked there and placed with the next click. Changes go to ``tracker/map_pins.json`` at once (map_pins.py) and ship with OotrR.

Checks that stand nowhere on a map (NPC gifts, songs, rewards) are listed beside the map for
the area shown. Under the squares: the area's pause-screen map, read from the player's own game
the first time the area is opened (tracker/map_images.py); a dungeon shows one floor at a time
(floor buttons), each check on the floor it was placed on (map_model.assign_floors). Any area
whose map cannot be read keeps a plain grid at true relative positions (top-down: x across, z down).
"""
import math
import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from oot_rando.gui import theme
from oot_rando.tracker import custom_maps as cm
from oot_rando.tracker import item_picker
from oot_rando.tracker import map_images as mi
from oot_rando.tracker import map_model as mm
from oot_rando.tracker import map_pins

WORLD = 'World'      # the pause screen's world map: first in the area list
DARK = '#2b2b2b'     # the canvas when there is no map image (grid)
SQUARE = 15          # pixels, whatever the zoom: markers stay readable
TILE = 22            # a marker with a game icon: the icon on a tile of its status colour
CARD_TILE = 26       # the icons in the hover card and the pinned column
GRID_METRES = 10
LINK_ARROW = 44     # pixels: the game's player arrow (its point fills about half the picture)


class MapView:
    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill='both', expand=True)
        self.rows, self.states, self.notes = [], {}, {}
        self.maps, self.current, self.views = [], None, {}
        self.found, self.hover, self.drag = [], None, None
        self.pinned_ids = set()
        self.show_filler = tk.BooleanVar(value=False)
        self.map_images, self.photo, self.photo_key, self.framed = None, None, None, set()
        self.custom_maps, self.placeholder_specs, self.placeholder_cache = None, None, {}
        self.lining = None               # pin editor: lining a map pack picture up (see line_up)
        self.waiting = False             # a redraw is planned for a map being extracted
        self.floor, self.floor_var = {}, tk.StringVar()      # dungeon -> floor shown
        self.floor_names, self.floor_key, self.floor_cache = [], None, (None, None)
        self.pins = map_pins.Pins()
        self.editor = os.environ.get('OOTRR_MAP_EDITOR', '').strip() not in ('', '0')
        self.editing = tk.BooleanVar(value=False)
        self.pin_drag, self.pinned = None, (None, [])
        self.placing, self.side_drag = None, None       # pin editor: a listed check to put on the map
        state = getattr(app, 'app_state', {}) or {}
        self.icons = tk.BooleanVar(value=bool(state.get('map_icons', False)))   # shapes in the squares
        self.age = tk.StringVar(value=state.get('map_age') if state.get('map_age') in ('child', 'adult') else 'child')
        self.adult = tk.BooleanVar(value=self.age.get() == 'adult')        # the Child | Adult switch
        self.game_age = tk.StringVar(value='')     # Link's age in the latest save read
        self.followed_age = None         # the in-game age the switch last followed
        self.followed_map = None         # the in-game map the view last followed
        self.auto_age = tk.BooleanVar(value=bool(state.get('map_auto_age', True)))
        self.auto_location = tk.BooleanVar(value=bool(state.get('map_auto_location', True)))
        self.into = {}                   # adult map -> its child map (links are kept on the child's)
        self.link_boxes, self.floor_boxes, self.link_drag = [], [], None
        self.ui_photos = {}              # (art, size) -> PhotoImage of pause-screen art (kept alive)
        self.card, self.card_tile = None, None      # the hover card: its boxes; the icon under the pointer
        self.group_drag, self.drag_start = None, None   # pin editor: a group moved; a check's place before a drag
        self.pinned_boxes = []           # pinned column: (box, action, value)
        self.spots, self.spot_boxes = [], []        # game places to name in the editor (Gold Skulltulas)
        self.linking = None              # pin editor: a listed logic row waiting for its twin's pin
        from oot_rando.tracker import check_twins
        self.twins = check_twins.Twins()
        self.live_where = None           # Link right now (live_memory.where), from the reader thread
        self.live_shown = None           # the reading the Link marker was drawn from
        self.live_stale = None           # (map, pos) just after a map change: the old position
        self.build()
        self.start_live()

    # ---- layout --------------------------------------------------------------------------
    def build(self):
        colors = self.app.colors
        bar = ttk.Frame(self.frame)
        bar.pack(fill='x', pady=(0, 8))
        self.picker = ttk.Combobox(bar, state='readonly', width=34)
        # Not shown: the World Map banners and the "World Map" button lead to every area now.
        self.picker.bind('<<ComboboxSelected>>', lambda event: self.select(self.picker.current()))
        # Child | Adult: off is child, on is adult (whose checks are shown).
        ttk.Label(bar, text='Child', style='Small.TLabel').pack(side='left', padx=(0, 4))
        # No keyboard focus: with no text of its own, its focus ring was a thin striped line by "Adult".
        ttk.Checkbutton(bar, variable=self.adult, command=self.toggle_age, takefocus=False).pack(side='left')
        ttk.Label(bar, text='Adult', style='Small.TLabel').pack(side='left', padx=(0, 0))
        ttk.Label(bar, textvariable=self.game_age, style='Small.TLabel').pack(side='left', padx=(8, 0))
        ttk.Checkbutton(bar, text='Auto Track Age', variable=self.auto_age,
                        command=lambda: self.toggle_follow('map_auto_age', self.auto_age)).pack(side='left', padx=(14, 0))
        ttk.Checkbutton(bar, text='Auto Track Location', variable=self.auto_location,
                        command=lambda: self.toggle_follow('map_auto_location', self.auto_location)).pack(side='left', padx=(14, 0))
        ttk.Checkbutton(bar, text='Accessibility icons', variable=self.icons,
                        command=self.toggle_icons).pack(side='left', padx=(14, 0))
        ttk.Checkbutton(bar, text='Show filler-only checks', variable=self.show_filler,
                        command=self.reload).pack(side='left', padx=(14, 0))
        if self.editor:
            ttk.Checkbutton(bar, text='Edit pins', variable=self.editing,
                            command=self.draw).pack(side='left', padx=(14, 0))
        for text, command in (('Fit', self.fit), ('−', lambda: self.zoom(1 / 1.4)), ('+', lambda: self.zoom(1.4))):
            ttk.Button(bar, text=text, width=3 if text != 'Fit' else 5, command=command).pack(side='right', padx=(4, 0))
        self.pack_button = ttk.Button(bar, text='Map pack', command=self.pack_menu)
        self.pack_button.pack(side='right', padx=(4, 8))

        self.legend = None               # the colours speak for themselves: no key above the map

        body = ttk.Frame(self.frame)
        body.pack(fill='both', expand=True)
        side = ttk.Frame(body, width=250)
        side.pack(side='right', fill='y', padx=(10, 0))
        side.pack_propagate(False)
        ttk.Label(side, text='Pinned', style='Small.TLabel').pack(anchor='w')
        self.pinned_canvas = tk.Canvas(side, highlightthickness=1, highlightbackground=colors['line'],
                                       background=colors['surface'], height=220)
        self.pinned_canvas.pack(fill='both', expand=True, pady=(0, 8))
        self.pinned_canvas.bind('<Configure>', lambda event: self.draw_pinned())
        self.pinned_canvas.bind('<ButtonRelease-1>', self.on_pinned_click)
        for button in ('<Button-3>', '<Button-2>'):      # right-click an icon: tick it too
            self.pinned_canvas.bind(button, lambda event: self.on_pinned_click(event, ticks_only=True))
        self.pinned_canvas.bind('<Motion>', self.on_pinned_motion)
        for event in theme.WHEEL_EVENTS:
            self.pinned_canvas.bind(event, self.on_pinned_wheel)
        side_label = ttk.Label(side, text='Not on the map', style='Small.TLabel')
        if self.editor:                       # the team's pin editor only: players never see it
            side_label.pack(anchor='w')
        self.side = ttk.Treeview(side, columns=('state',), show='tree', selectmode='browse')
        self.side.column('#0', width=170, stretch=True)
        self.side.column('state', width=70, stretch=False)
        for status, colour in mm.COLOURS.items():
            self.side.tag_configure(status, foreground=colour)
        if self.editor:
            self.side.pack(fill='both', expand=True)
        self.side.bind('<Double-1>', self.toggle_side)
        for button in ('<Button-3>', '<Button-2>'):
            self.side.bind(button, self.on_side_menu)
        self.side.bind('<ButtonPress-1>', self.on_side_press, add='+')
        self.side.bind('<ButtonRelease-1>', self.on_side_release, add='+')

        self.canvas = tk.Canvas(body, highlightthickness=1, highlightbackground=colors['line'],
                                background=DARK, cursor='crosshair')   # dark, like the pause screen
        self.canvas.pack(side='left', fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda event: self.draw())
        self.canvas.bind('<Motion>', self.on_motion)
        self.canvas.bind('<Leave>', lambda event: self.set_hover(None))
        self.canvas.bind('<ButtonPress-1>', self.on_press)
        self.canvas.bind('<B1-Motion>', self.on_drag)
        self.canvas.bind('<ButtonRelease-1>', self.on_release)
        for button in ('<Button-3>', '<Button-2>'):        # right click (Button-2 on macOS)
            self.canvas.bind(button, self.on_menu)
        for event in theme.WHEEL_EVENTS:
            self.canvas.bind(event, self.on_wheel)

    # ---- data in -------------------------------------------------------------------------
    def update(self, rows, states, notes, spots=None):
        """Called by the tracker on every refresh: new states, maybe a new seed."""
        new_seed = rows is not self.rows
        self.rows, self.states, self.notes = rows, states, notes or {}
        self.spots = list(spots or ())
        age = getattr(getattr(self.app, 'tracker', None), 'game_age', None)
        self.game_age.set(f'(in game: {age})' if age else '')
        place = getattr(getattr(self.app, 'tracker', None), 'game_map', None)
        age_changed = False
        if age and age != self.followed_age and self.auto_age.get():   # Link changed age: the switch
            self.followed_age = age                     # follows, and stays put until he does again
            if age != self.age.get():
                self.adult.set(age == 'adult')
                self.age.set(age)
                self.pinned = (None, [])
                age_changed = True
        if new_seed:
            self.views.clear()
            self.reload()
        elif age_changed:
            self.toggle_age()
        if place and place != self.followed_map and self.auto_location.get() and self.live_where is None:
            # (With the game read live, live_tick follows Link at once; the save lags behind.)
            self.followed_map = place                   # Link went elsewhere: the map follows him
            if self.follow_map(place):
                return
        if not new_seed and not age_changed:
            self.draw()

    def toggle_icons(self):
        if hasattr(self.app, 'write_app_state'):
            self.app.write_app_state(map_icons=bool(self.icons.get()))
        self.draw()

    def toggle_follow(self, key, var):
        """Auto Track Age / Location switched: remembered, and followed at once when on."""
        if hasattr(self.app, 'write_app_state'):
            self.app.write_app_state(**{key: bool(var.get())})
        if var.get():
            self.followed_age = self.followed_map = None      # catch up with the game now
            self.update(self.rows, self.states, self.notes, self.spots)

    def follow_map(self, place):
        """Show the map Link is on (``place``: a map name from the save), when the tracker has it."""
        names = [name for name, _, _ in self.maps]
        for name in (place, self.into.get(place), self.for_age(place) if names else None):
            if name and name in names:
                if name != self.current:
                    self.select(names.index(name))
                return True
        return False

    def toggle_age(self):
        """Child <-> adult: only the checks that age can get; the same map stays on screen."""
        self.age.set('adult' if self.adult.get() else 'child')
        if hasattr(self.app, 'write_app_state'):
            self.app.write_app_state(map_age=self.age.get())
        current = self.current and mm.age_map(self.current, self.age.get())
        self.current = current                       # Market: the same area at the other age
        self.reload()
        names = [name for name, _, _ in self.maps]
        if current in names:
            self.select(names.index(current))

    def for_age(self, map_name):
        """``map_name``, or its other-age map when that is the one the age switch shows."""
        map_name = mm.age_map(map_name, self.age.get())    # Market, Hyrule Castle…: the age's map
        key = mm.AGE.sub('', map_name)
        return next((name for name, _, _ in self.maps if mm.AGE.sub('', name) == key), map_name)

    def link_map(self, map_name=None):
        """Where a map's links are kept: young and adult maps of an area share them, also where
        the two ages are different pictures (kept with the child map)."""
        map_name = map_name or self.current
        return mm.age_map(self.into.get(map_name, map_name), 'child')

    def shown(self):
        """The rows with the team's pin corrections applied (cached until either changes)."""
        key = (id(self.rows), self.pins.version, self.age.get(), self.custom().version)
        if self.pinned[0] != key:
            # Each check on its own area's map: boss rewards by their heart, Lake Hylia off Hyrule
            # Field's layouts, a check in two areas' layouts on its own one.
            keep = [area for area, _, _ in mm.MERGED_AREAS if self.has_picture(area)]
            tracker = getattr(self.app, 'tracker', None)
            ages = tracker.logic_ages() if tracker is not None and hasattr(tracker, 'logic_ages') else {}
            placed = mm.merged_areas(mm.named_zones(mm.own_places(mm.sub_area_places(mm.boss_places(
                mm.shared_places(mm.fixed_ages(mm.logic_ages(self.rows, ages))))))), keep)
            rows, self.into = mm.one_age(placed)         # one map per area: young and adult together
            self.unpinned = rows                         # the game's own places: they set the floors' heights
            if self.pins.rename_maps(self.into):         # links and placed checks move to that map
                self.save_pins()
            age = self.age.get()                         # only what that age can get (both: both)
            pinned = self.pinned_itself
            applied = [row for row in mm.shared_places(mm.boss_follow(self.pins.apply(placed), pinned))
                       if age in mm.row_ages(row)]
            every = mm.one_age(mm.boss_follow(self.pins.apply(placed), pinned))[0]
            self.every = every                               # every age's checks
            self.pinned = ((id(self.rows), self.pins.version, age), mm.one_age(applied)[0])
        return self.pinned[1]

    def pinned_itself(self, row):
        """Whether the pin editor moved this check itself (in any of its areas)."""
        name = row.get('name')
        areas = {place.get('area') for place in row.get('places') or ()} | {row.get('zone')}
        return any(self.pins.get(area, name) for area in areas if area)

    def area_maps(self):
        """[(map, label, checks)]: every area of the seed, the age's own map where the two ages'
        pictures differ (Market), and areas that age can get nothing from kept with 0, so the age
        switch never drops the area shown."""
        shown = self.shown()
        counts = {name: count for name, _, count in mm.map_list(shown, self.show_filler.get(), ages=False)}
        age, result, seen = self.age.get(), [], set()
        every = mm.map_list(getattr(self, 'every', ()), self.show_filler.get(), ages=False)
        labels = {name: label for name, label, _ in every}
        for name, label, _ in every:
            name = mm.age_map(name, age)
            if name not in seen:
                seen.add(name)
                result.append((name, labels.get(name, label), counts.get(name, 0)))
        return result

    def reload(self):
        """The list of areas (after a new seed or the filler toggle), keeping the area shown."""
        self.maps = self.area_maps()
        if self.maps:                                    # the world map tops the list
            self.maps.insert(0, (WORLD, 'World Map', sum(count for _, _, count in self.maps)))
        self.picker.configure(values=[f'{label}  ({count})' for _, label, count in self.maps])
        names = [name for name, _, _ in self.maps]
        if self.current in names:
            self.picker.current(names.index(self.current))
        elif names:
            self.select(0)
            return
        else:
            self.current = None
            self.picker.set('')
        self.draw()

    def select(self, index):
        if 0 <= index < len(self.maps):
            self.current = self.maps[index][0]
            self.picker.current(index)
            self.set_hover(None)
            self.draw()

    # ---- drawing -------------------------------------------------------------------------
    def images(self):
        """The area maps of the game file set in Settings (recreated if it changes)."""
        nup = self.app.nup.get() if hasattr(self.app, 'nup') else ''
        wanted = Path(nup) if nup else None           # Path: "D:/x" and "D:\\x" are the same file
        if self.map_images is None or self.map_images.nup != wanted:
            from oot_rando.paths import state_dir
            self.map_images = mi.MapImages(state_dir() / 'maps', nup or None)
            self.framed.clear()
            self.map_images.prefetch()      # every map in one pass: later area switches are instant
        return self.map_images

    def background(self):
        """(PIL image, calibration) of the area shown, or (None, None): grid."""
        if not self.current:
            return None, None
        images = self.images()
        if self.current == WORLD:
            world = images.ui_image(mi.WORLD_TEXTURE)                          # None: still being read
            if world is not None and self.age.get() == 'adult':   # Ganondorf's smoke over the castle
                world = images.adult_world() or world
            return world, mi.WORLD_CALIBRATION
        custom = self.custom()
        floor = self.floor.get(self.current)
        calibration = images.calibration(self.current)
        if custom.has(self.current):                     # a map pack's picture comes first
            picture = custom.image(self.current, floor)
            if picture is not None and custom.overlay(self.current) and calibration:
                base = images.image(self.current, floor=floor)
                if base is None:                         # the game's map is still being read
                    return None, calibration
                key = (self.current, floor, id(base), id(picture), custom.version)
                if getattr(self, 'overlaid', (None,))[0] != key:
                    self.overlaid = (key, cm.laid_over(base, calibration, picture, custom.calibration(self.current)))
                return self.overlaid[1], calibration
            if picture is not None:
                return picture, custom.calibration(self.current)
        if not calibration:
            return self.placeholder(self.current, floor)  # our own sketch, or (None, None): grid
        base = images.image(self.current, floor=self.floor.get(self.current))
        sketch, sketch_calibration = self.placeholder(self.current, floor, overlay=True)
        if base is not None and sketch is not None:     # our paths over the game's trees or sand
            key = (self.current, floor, id(base), id(sketch), 'sketch')
            if getattr(self, 'overlaid', (None,))[0] != key:
                self.overlaid = (key, cm.laid_over(base, calibration, sketch, sketch_calibration))
            return self.overlaid[1], calibration
        return base, calibration

    # ---- map pack and placeholders ---------------------------------------------------------
    def custom(self):
        """The player's map pack (tracker data, outside the repo)."""
        if self.custom_maps is None:
            from oot_rando.paths import state_dir
            self.custom_maps = cm.CustomMaps(state_dir() / 'map_pack')
        return self.custom_maps

    def placeholder(self, map_name, floor=None, overlay=False):
        """(image, calibration) of our own sketch of a map the game has none of, or (None, None).
        ``overlay``: the sketch of paths drawn over a game map (Lost Woods, Mirage Desert)."""
        if self.placeholder_specs is None:
            self.placeholder_specs = cm.load_placeholders()
        spec = self.placeholder_specs.get(map_name)
        if not spec and overlay:                         # the adult map shares the child's paths
            spec = self.placeholder_specs.get(mm.AGE.sub('_Child', map_name))
        if not spec or bool(spec.get('overlay')) != overlay:
            return None, None
        key = (map_name, floor if spec.get('floors') else None)
        if key not in self.placeholder_cache:
            try:
                self.placeholder_cache[key] = cm.placeholder(spec, floor=key[1])
            except Exception:                            # noqa: BLE001 - no PIL…: the grid
                self.placeholder_cache[key] = (None, None)
        return self.placeholder_cache[key]

    def levels(self, map_name=None):
        """The floors of a map pack picture or of a sketch ([{'name', 'min_y', 'max_y'}]), or []."""
        map_name = map_name or self.current
        if not map_name:
            return []
        if self.custom().has(map_name):
            return self.custom().levels(map_name)
        if self.images().calibration(map_name):
            return []
        if self.placeholder_specs is None:
            self.placeholder_specs = cm.load_placeholders()
        return cm.placeholder_levels(self.placeholder_specs.get(map_name) or {})

    def floor_list(self, map_name=None):
        """Floor names of the map shown (pack, sketch or the game's), bottom first; [] for one level."""
        map_name = map_name or self.current
        levels = self.levels(map_name)
        if levels:
            return [l['name'] for l in levels]
        if self.custom().has(map_name or ''):
            return []
        return self.images().floors(map_name)

    def has_picture(self, area):
        if self.placeholder_specs is None:
            self.placeholder_specs = cm.load_placeholders()
        return self.custom().has(area) or area in self.placeholder_specs

    def pack_menu(self):
        """The "Map pack" button: import a pack (pictures of maps the game has none of), or remove it."""
        menu = tk.Menu(self.canvas, tearoff=False)
        menu.add_command(label='Import map pack…', command=self.import_pack)
        custom = self.custom()
        label = f'Remove map pack ({len(custom.maps)} maps)' if custom.maps else 'Remove map pack'
        menu.add_command(label=label, command=self.remove_pack, state='normal' if custom.maps else 'disabled')
        if self.editor:
            menu.add_separator()
            menu.add_command(label='Export map pack…', command=self.export_pack,
                             state='normal' if custom.maps else 'disabled')
        x, y = self.pack_button.winfo_rootx(), self.pack_button.winfo_rooty() + self.pack_button.winfo_height()
        menu.tk_popup(x, y)

    def pack_changed(self):
        self.photo_key = None
        self.views.pop(self.current, None)
        self.framed.discard(self.current)
        self.reload()

    def import_pack(self):
        source = filedialog.askopenfilename(parent=self.canvas, title='Import map pack',
                                            filetypes=[('Map pack', '*.zip'), ('All files', '*.*')])
        if not source:
            return
        try:
            count = self.custom().import_pack(source)
        except (cm.PackError, OSError) as error:
            messagebox.showerror('Map pack', str(error), parent=self.canvas)
            return
        self.app.status.set(f'Map pack imported: {count} maps.')
        self.pack_changed()

    def remove_pack(self):
        if messagebox.askyesno('Map pack', 'Remove the map pack? Its maps go back to the sketches '
                               '(you can import it again).', parent=self.canvas):
            self.custom().clear()
            self.app.status.set('Map pack removed.')
            self.pack_changed()

    def export_pack(self):
        target = filedialog.asksaveasfilename(parent=self.canvas, title='Export map pack',
                                              defaultextension='.zip', initialfile='OotrR map pack.zip',
                                              filetypes=[('Map pack', '*.zip')])
        if not target:
            return
        try:
            self.custom().export_pack(target)
        except (cm.PackError, OSError) as error:
            messagebox.showerror('Map pack', str(error), parent=self.canvas)
            return
        self.app.status.set(f'Map pack saved: {target}')

    def set_picture(self):
        """Pin editor: use a picture (a screenshot…) for this map, framed around its checks, then
        line it up."""
        source = filedialog.askopenfilename(parent=self.canvas, title=f'Picture for {self.label_of(self.current)}',
                                            filetypes=[('Pictures', '*.png *.jpg *.jpeg *.webp')])
        if not source:
            return
        try:
            from PIL import Image
            with Image.open(source) as opened:
                size = opened.size
            points = [(m.x, m.z) for m in self.found]
            self.custom().set_picture(self.current, source, cm.framing(points, size))
        except Exception as error:                       # noqa: BLE001
            messagebox.showerror('Map pack', f'This picture cannot be used: {error}', parent=self.canvas)
            return
        self.pack_changed()
        self.line_up()

    def remove_picture(self):
        self.custom().remove(self.current)
        self.lining = None
        self.pack_changed()

    def line_up(self):
        """Pin editor: line the pack's picture up with the checks, by two pairs of clicks: a spot
        on the picture where a check is drawn, then that check's square."""
        self.lining = {'map': self.current, 'pairs': [], 'pending': None}
        self.app.status.set('Line up 1/2: click where a check is drawn on the picture.')
        self.draw()

    def lining_click(self, event):
        """A click while lining up (True: the click was used)."""
        lining = self.lining
        if not lining or lining['map'] != self.current or not self.custom().has(self.current):
            self.lining = None
            return False
        picture = self.custom().image(self.current)
        calibration = self.custom().calibration(self.current)
        step = len(lining['pairs']) + 1
        if lining['pending'] is None:
            x, z = self.view().to_world(event.x, event.y)
            lining['pending'] = cm.picture_point(calibration, picture.size, x, z)
            self.app.status.set(f'Line up {step}/2: now click that check\'s square.')
            return True
        marker = self.marker_at(event)
        if marker is None:
            self.app.status.set(f'Line up {step}/2: click the square of the check you picked on the picture.')
            return True
        lining['pairs'].append((lining['pending'], (marker.x, marker.z)))
        lining['pending'] = None
        if len(lining['pairs']) < 2:
            self.app.status.set('Line up 2/2: click where another check, far from the first, is drawn on the picture.')
            return True
        try:
            self.custom().set_calibration(self.current, cm.lined_up(picture.size, lining['pairs']))
            self.app.status.set('Lined up. Not quite right? Line it up again with points further apart.')
        except cm.PackError as error:
            self.app.status.set(str(error))
        self.lining = None
        self.pack_changed()
        return True

    def floors(self):
        """For a dungeon: (floor_of(check), floor shown, whether the floor shapes are there yet);
        (None, None, True) for an overworld map."""
        images = self.images()
        levels = self.levels()
        if levels:                                       # a pack's or a sketch's floors: by height
            names = [l['name'] for l in levels]

            def floor_of(check):
                if check.floor in names:
                    return check.floor
                return cm.level_of(levels, check.y)
            totals = mm.floor_counts(mm.map_checks(self.shown(), self.current, self.show_filler.get()), floor_of)
            self.boss_floors = self.floors_of_boss(floor_of)
            floor = self.floor.get(self.current)
            if floor not in names:
                floor = '1F' if '1F' in names else names[0]
                self.floor[self.current] = floor
            self.set_floor_buttons(names, totals)
            self.floor_var.set(floor)
            return floor_of, floor, True
        names = images.floors(self.current) if not self.custom().has(self.current) else []
        if not names:
            self.set_floor_buttons([], {})
            return None, None, True
        shapes = images.floor_shapes(self.current)
        key = (self.current, id(self.rows), self.pins.version, shapes is not None)
        if self.floor_cache[0] != key:
            every = mm.map_checks(self.shown(), self.current, True)   # filler too: same floors either way
            game = set()
            for c in mm.map_checks(getattr(self, 'unpinned', None) or self.shown(), self.current, True):
                game.add((c.x, c.z, c.y))
            own = [c for c in every if (c.x, c.z, c.y) in game]
            moved = [c for c in every if (c.x, c.z, c.y) not in game]
            self.floor_cache = (key, mm.assign_floors(own, shapes or [(n, None) for n in names], extra=moved))
        assignment = self.floor_cache[1]

        def floor_of(check):
            if check.floor in names:                     # put on its floor by hand (map_pins)
                return check.floor
            return assignment.get((check.x, check.z, check.y), names[0])
        totals = mm.floor_counts(mm.map_checks(self.shown(), self.current, self.show_filler.get()), floor_of)
        self.boss_floors = self.floors_of_boss(floor_of)
        floor = self.floor.get(self.current)
        if floor not in names:                     # first visit: the way in (1F), else the busiest floor
            floor = '1F' if totals.get('1F') else max(names, key=lambda n: totals.get(n, 0))
            self.floor[self.current] = floor
        self.set_floor_buttons(names, totals)
        self.floor_var.set(floor)
        return floor_of, floor, shapes is not None

    BOSS_CATEGORIES = ('full_boss', 'full_bossheart')

    def floors_of_boss(self, floor_of):
        """The floors the dungeon's boss checks (its reward, its heart container) are shown on."""
        return {floor_of(check) for check in mm.map_checks(self.shown(), self.current, True)
                if check.category in self.BOSS_CATEGORIES}

    def set_floor_buttons(self, names, totals):
        """The dungeon's floors, top floor first, as drawn in the floor column on the map."""
        self.floor_key = [(name, f'{name} ({totals.get(name, 0)})') for name in reversed(names)]

    def set_floor(self, name):
        if self.current:
            self.floor[self.current] = name
            self.set_hover(None)
            self.draw()

    def view(self):
        width, height = max(self.canvas.winfo_width(), 50), max(self.canvas.winfo_height(), 50)
        image, calibration = self.background()
        if image is not None and self.current not in self.framed:
            self.views.pop(self.current, None)          # the map just arrived: frame the whole area
            self.framed.add(self.current)
        view = self.views.get(self.current)
        if view is None:
            if image is not None:
                rect = mi.world_rect(calibration, image.size)
                view = mm.View(width, height, rect, margin=6)
            else:
                view = mm.View.around(self.found, width, height)
            self.views[self.current] = view
        view.resize(width, height)
        return view

    def draw(self):
        canvas = self.canvas
        canvas.delete('all')
        floor_of, floor, shapes_ready = self.floors() if self.current else (None, None, True)
        radius = -1 if self.editing.get() else mm.GROUP_RADIUS
        self.found = mm.markers(self.shown(), self.states, self.current, self.notes, self.show_filler.get(),
                                floor=floor, floor_of=floor_of, radius=radius,
                                groups=self.pins.groups_on(self.link_map()) if self.current else None,
                                empty_groups=self.editing.get()) if self.current else []
        self.card = None
        if self.hover is not None:          # the card shows the marker as it is now (a tick just made)
            ids = [c.id for c in self.hover.checks]
            self.hover = next((m for m in self.found if [c.id for c in m.checks] == ids
                               and m.name == self.hover.name), None)
        self.draw_legend()
        self.fill_side()
        self.draw_pinned()
        if not self.current:
            canvas.create_text(20, 20, anchor='nw', fill='#d0d0d0',
                               text='No check of this seed has a place on a map.\n'
                                    'Generate the seed again with this version to get map positions.')
            return
        view = self.view()
        image, calibration = self.background()
        if image is None or not self.draw_image(view, image, calibration):
            self.draw_grid(view)
        preparing = bool(getattr(self.images(), '_prefetching', False) and self.images().status)
        if (image is None and calibration or not shapes_ready or preparing) and not self.waiting:
            self.waiting = True                          # being extracted: look again shortly
            self.canvas.after(700 if preparing else 250, self.recheck)
        status = self.images().status
        if status:
            canvas.create_text(8, view.height - 8, anchor='sw', text=status, fill='#d0d0d0',
                               font=self.app.fonts.small)
        self.draw_links(view, floor)
        self.draw_spots(view)
        self.pinned_ids = {i for entry in self.pinned_entries() for i in entry.get('ids', ())}
        for marker in mm.draw_order(self.found):
            self.draw_marker(marker, view)
        self.draw_floor_column(view, floor)
        self.draw_world_button()
        self.draw_link(view)
        if self.hover is not None:
            self.draw_card(self.hover, view)

    # ---- Link, live (tracker/live_memory.where) -----------------------------------------------
    LIVE_PERIOD = 0.1                 # seconds between readings while the game answers
    LIVE_RETRY = 3.0                  # seconds between attempts while it does not
    FRAME_MS = 16                     # the marker glides between readings at about 60 frames a second
    GLIDE = 0.25                      # share of the way to the latest reading covered each frame
    SNAP_METRES = 12.0                # a longer jump (a warp, a loading zone) is not glided

    def start_live(self):
        """Read Link's position from the running game (Longshot / an emulator) in the background."""
        from oot_rando.tracker import live_memory
        if not live_memory.supported():
            return

        def run():
            data = None
            while not getattr(self.app, 'closed', False):
                try:
                    data = data or live_memory.LiveGameData()
                    self.live_where = data.where()
                    pause = self.LIVE_PERIOD
                except Exception:                   # noqa: BLE001 - game closed, loading, no save…
                    self.live_where = None
                    pause = self.LIVE_RETRY
                time.sleep(pause)
        self.link_glide = None           # (map, x, z, rot) drawn now, gliding towards the reading
        threading.Thread(target=run, name='map-live-link', daemon=True).start()
        self.canvas.after(250, self.live_tick)

    def live_map(self, where):
        """The map of this list that shows ``where`` (its Banc map, or that area at the shown age)."""
        place = where and where.get('map')
        if not place:
            return None
        names = [name for name, _, _ in self.maps]
        for name in (place, self.into.get(place), self.for_age(place) if names else None):
            if name and name in names:
                return name
        return None

    def live_tick(self):
        if getattr(self.app, 'closed', False):
            return
        try:
            where = self.live_where
            if where is not self.live_shown:
                previous, self.live_shown = self.live_shown, where
                if where and previous and where.get('map') != previous.get('map'):
                    # The map name changes a moment before the position: hide the old one.
                    self.live_stale = (where.get('map'), where.get('pos'))
                place = self.live_map(where)
                if (place and place != self.current and self.auto_location.get()
                        and where.get('map') != self.followed_map):
                    self.followed_map = where.get('map')
                    self.follow_map(where['map'])       # draws the new map, Link included
            if self.current and self.glide():
                view = self.views.get(self.current)      # as last drawn: no background lookup each frame
                self.draw_link(view if view is not None else self.view())
        except tk.TclError:
            return
        self.canvas.after(self.FRAME_MS, self.live_tick)

    def glide(self):
        """Move the drawn Link a step towards the latest reading. True when he moved (or appeared,
        or went away): the marker needs drawing again."""
        where = self.live_where
        if not where or not where.get('pos'):
            changed, self.link_glide = self.link_glide is not None, None
            return changed
        x, _, z = where['pos']
        rot = where.get('rot') or 0.0
        drawn = self.link_glide
        if drawn is None or drawn[0] != where.get('map') or math.hypot(x - drawn[1], z - drawn[2]) > self.SNAP_METRES:
            self.link_glide = (where.get('map'), x, z, rot)
            return True
        _, dx, dz, drot = drawn
        turn = (rot - drot + 180.0) % 360.0 - 180.0       # the short way round
        step = (dx + (x - dx) * self.GLIDE, dz + (z - dz) * self.GLIDE, drot + turn * self.GLIDE)
        if math.hypot(step[0] - dx, step[1] - dz) < 0.005 and abs(turn) < 0.5:
            return False                                   # settled: nothing to redraw
        self.link_glide = (where.get('map'),) + step
        return True

    def draw_link(self, view):
        """Link on the map shown: the game's own red player arrow, turned the way he faces (a
        green dot while the arrow is not read from the game yet), where :meth:`glide` has him."""
        where, drawn = self.live_where, getattr(self, 'link_glide', None)
        if (not where or not where.get('pos') or drawn is None or self.live_map(where) != self.current
                or self.editing.get()):
            self.canvas.delete('link')
            return
        if self.live_stale and self.live_stale == (where.get('map'), where.get('pos')):
            self.canvas.delete('link')
            return
        self.live_stale = None
        _, x, z, rot = drawn
        sx, sy = view.to_screen(x, z)
        # Facing (degrees, -180..180): forward is (-sin, -cos) in (x, z), checked against a walk
        # (07/12); the arrow points up, so it turns -rot degrees clockwise.
        angle = -round(rot / 5) * 5 % 360
        arrow = self.ui_photo(('player', LINK_ARROW, angle),
                              lambda: turned(self.art('MapIconPlayer_01', (LINK_ARROW, LINK_ARROW)), angle))
        shadow = arrow and self.ui_photo(('player-sh', LINK_ARROW, angle), lambda: turned(
            self.art('MapIconPlayerSh_00', (LINK_ARROW, LINK_ARROW), (0, 0, 0, 150)), angle))
        items = self.canvas.find_withtag('link')
        kinds = [self.canvas.type(i) for i in items]
        wanted = (['image', 'image'] if shadow else ['image']) if arrow else ['oval']
        if kinds != wanted:                     # first drawing, or the art just arrived: rebuild
            self.canvas.delete('link')
            if arrow is not None:
                if shadow is not None:
                    self.canvas.create_image(sx + 1, sy + 2, image=shadow, tags='link')
                self.canvas.create_image(sx, sy, image=arrow, tags='link')
            else:
                r = 7
                self.canvas.create_oval(sx - r, sy - r, sx + r, sy + r, fill='#2fb344', outline='#ffffff',
                                        width=2, tags='link')
            self.canvas.tag_raise('link')
            return
        if arrow is None:                       # the dot: just moved
            r = 7
            self.canvas.coords(items[0], sx - r, sy - r, sx + r, sy + r)
            return
        if shadow is not None:
            self.canvas.coords(items[0], sx + 1, sy + 2)
            self.canvas.itemconfigure(items[0], image=shadow)
        self.canvas.coords(items[-1], sx, sy)
        self.canvas.itemconfigure(items[-1], image=arrow)
        self.canvas.tag_raise('link')

    def recheck(self):
        self.waiting = False
        self.draw()

    def draw_image(self, view, image, calibration):
        """The visible part of the area map, scaled to the view; False if it cannot be drawn."""
        try:
            from PIL import Image, ImageTk
        except ImportError:
            return False
        key = (self.current, self.floor.get(self.current), round(view.zoom, 4), round(view.pan_x), round(view.pan_y),
               view.width, view.height, id(image), tuple(sorted((calibration or {}).items()))[:3])
        if key != self.photo_key:
            left, top = view.to_world(0, 0)
            right, bottom = view.to_world(view.width, view.height)
            box, world = mi.crop_box(calibration, image.size, (left, top, right, bottom))
            if box is None:
                self.photo, self.photo_key = None, key
                return True                                  # the map is off screen: nothing to draw
            x0, y0 = view.to_screen(world[0], world[1])
            x1, y1 = view.to_screen(world[2], world[3])
            size = (max(1, min(int(x1 - x0), 6000)), max(1, min(int(y1 - y0), 6000)))
            part = image.crop(box).resize(size, Image.BILINEAR)
            self.photo, self.photo_key, self.photo_at = ImageTk.PhotoImage(part), key, (x0, y0)
            # The paper's own grain goes on past its edges, so zooming out shows parchment, not a
            # flat colour: the map image's pixel (0, 0) is at ``origin``, ``scale`` screen px each.
            scale = (x1 - x0) / max(box[2] - box[0], 1)
            origin = (x0 - box[0] * scale, y0 - box[1] * scale)
            paper = self.images().paper_image(self.current)
            texture = (parchment(paper, image.height, scale, origin, (view.width, view.height))
                       if paper is not None else None)
            self.texture = ImageTk.PhotoImage(texture) if texture is not None else None
        paper = self.images().paper_image(self.current)
        self.canvas.configure(background=mi.paper_colour(paper if paper is not None else image))
        if getattr(self, 'texture', None) is not None:
            self.canvas.create_image(0, 0, anchor='nw', image=self.texture)
        if self.photo is not None:
            self.canvas.create_image(*self.photo_at, anchor='nw', image=self.photo)
        return True

    def draw_grid(self, view):
        self.canvas.configure(background=DARK)
        colour = '#3d3d3d'                               # faint on the dark canvas
        left, top = view.to_world(0, 0)
        right, bottom = view.to_world(view.width, view.height)
        step = GRID_METRES
        while step * view.scale < 18:            # never denser than one line every 18 px
            step *= 2
        x = left - left % step
        while x <= right:
            px, _ = view.to_screen(x, 0)
            self.canvas.create_line(px, 0, px, view.height, fill=colour)
            x += step
        z = top - top % step
        while z <= bottom:
            _, py = view.to_screen(0, z)
            self.canvas.create_line(0, py, view.width, py, fill=colour)
            z += step

    # ---- links and floors (drawn on the map) ----------------------------------------------
    def label_of(self, map_name):
        return next((label for name, label, _ in self.maps if name == map_name), None) or mm.map_label(map_name)

    def ui_photo(self, key, make):
        """A PhotoImage of pause-screen art, made once by ``make()`` (None while the art is missing)."""
        if key not in self.ui_photos:
            try:
                from PIL import ImageTk
                image = make()
            except Exception:
                image = None
            if image is None:
                return None
            self.ui_photos[key] = ImageTk.PhotoImage(image)
        return self.ui_photos[key]

    def area_map(self, area):
        """The map in the area list for a game location (KokiriForest -> KokiriForest_Child), or None."""
        wanted = {area, mm.age_map(area, self.age.get())}
        for name, _, _ in self.maps:
            if name != WORLD and mm.AGE.sub('', name).replace('_Alternative', '') in wanted:
                return name
        return None

    def draw_banners(self, view):
        """The world map's name banners, where the game draws them: a click opens the area, the
        square on the end tells how much is left there."""
        self.banner_boxes = []
        if self.current != WORLD:
            return
        images = self.images()
        fill, outline = images.ui_image('MapLocationNameBgFill_00'), images.ui_image('MapLocationNameBgOutline_00')
        adult = self.age.get() == 'adult'
        banners = list(images.world_banners())
        for extra in mi.EXTRA_BANNERS:
            beside = next((b for b in banners if b['area'] == extra['beside']), None)
            if beside is not None:
                banners.append(dict(beside, area=extra['area'], name=extra['name'], adult_area=None,
                                    adult_name=None, x=beside['x'] + extra['dx'], z=beside['z'] + extra['dz'],
                                    age=extra.get('age'), green=extra.get('green'), dungeon=False))
        for banner in banners:
            if banner.get('age') and banner['age'] != self.age.get():
                continue
            if adult and banner.get('adult_area'):           # Hyrule Castle -> Ganondorf's Castle
                banner = dict(banner, area=banner['adult_area'], name=banner.get('adult_name') or banner['name'])
            x0, y0 = view.to_screen(banner['x'] - banner['width'] / 2, banner['z'] - banner['height'] / 2)
            x1, y1 = view.to_screen(banner['x'] + banner['width'] / 2, banner['z'] + banner['height'] / 2)
            x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
            width, height = int(x1 - x0), int(y1 - y0)
            if width < 8 or height < 4:
                continue
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            size = max(7, min(int(height * 0.34), 40))
            green = bool(banner.get('green') or banner.get('dungeon'))   # dungeons: the green ribbon
            text = self.canvas.create_text(cx, cy - height * mi.BANNER_TEXT_RISE, text=mm.shown_region(banner['name']),
                                           fill=mi.BANNER_GREEN_TEXT if green else mi.BANNER_TEXT, font=(self.banner_family(), -size, 'bold'))
            bbox = self.canvas.bbox(text)
            if bbox:                                     # the banner fits its name, as in the game
                width = min(width, int(bbox[2] - bbox[0] + height * 1.9))   # room for the curled ends
                x0, x1 = cx - width / 2, cx + width / 2
            art = None
            if fill is not None and outline is not None:
                art = self.ui_photo(('banner', width, height, green), lambda: mi.banner_art(
                    fill, outline, (width, height), mi.BANNER_GREEN if green else None))
            if art is not None:
                back = self.canvas.create_image(x0, y0, anchor='nw', image=art)
            else:
                back = self.canvas.create_rectangle(x0, y0 + height * 0.18, x1, y1 - height * 0.18, fill='#d6c474',
                                                    outline='#342816', width=2)
            self.canvas.tag_lower(back, text)
            target = self.area_map(banner['area'])
            if target is None:                           # merged into another area (no picture)
                into = next((b for a, b, _ in mm.MERGED_AREAS if a == banner['area']), None)
                target = into and self.area_map(into)
            status = (mm.map_status(self.shown(), self.states, target, self.show_filler.get())
                      or 'cleared') if target else None      # grey: nothing there at this age
            if status:
                draw_square(self.canvas, x1 - height * 0.2, y0 + height * 0.3, SQUARE, status, self.icons.get())
            box = (x0 + width * 0.06, y0 + height * 0.18, x1 - width * 0.06, y1 - height * 0.18)
            self.banner_boxes.append((box, banner, target))

    WORLD_BUTTON_HEIGHT = 46

    def fixed_banner(self, label, x, y, anchor='nw'):
        """A name ribbon fixed on screen (pan and zoom leave it in place); its click box."""
        images = self.images()
        fill, outline = images.ui_image('MapLocationNameBgFill_00'), images.ui_image('MapLocationNameBgOutline_00')
        height = self.WORLD_BUTTON_HEIGHT
        text = self.canvas.create_text(0, 0, text=label, fill=mi.BANNER_TEXT, anchor='center',
                                       font=(self.banner_family(), -int(height * 0.36), 'bold'))
        bbox = self.canvas.bbox(text)
        width = int((bbox[2] - bbox[0]) if bbox else height * 0.2 * len(label)) + int(height * 1.9)
        x0 = x - width / 2 if anchor == 'n' else x
        self.canvas.coords(text, x0 + width / 2, y + height / 2 - height * mi.BANNER_TEXT_RISE)
        art = None
        if fill is not None and outline is not None:
            art = self.ui_photo(('banner', width, height), lambda: mi.banner_art(fill, outline, (width, height)))
        if art is not None:
            back = self.canvas.create_image(x0, y, anchor='nw', image=art)
        else:
            back = self.canvas.create_rectangle(x0, y + height * 0.18, x0 + width, y + height * 0.82,
                                                fill='#d6c474', outline='#342816', width=2)
        self.canvas.tag_lower(back, text)
        return (x0 + width * 0.06, y + height * 0.15, x0 + width * 0.94, y + height * 0.85)

    def draw_world_button(self):
        """On every map but the world map: a "World Map" banner fixed in the top left (a click goes
        back to the world map) and the area's name fixed in the top middle (a click fits the map)."""
        self.world_button_box = self.title_box = None
        if self.current == WORLD or not any(name == WORLD for name, _, _ in self.maps):
            return
        self.world_button_box = self.fixed_banner('World Map', 10, 8)
        label = next((label for name, label, _ in self.maps if name == self.current), None)
        if label:
            width = int(self.canvas.winfo_width() or 0)
            self.title_box = self.fixed_banner(label, max(width, 1) / 2, 8, anchor='n')

    def on_title(self, event):
        box = getattr(self, 'title_box', None)
        return bool(box and box[0] <= event.x <= box[2] and box[1] <= event.y <= box[3])

    def on_world_button(self, event):
        box = getattr(self, 'world_button_box', None)
        return bool(box and box[0] <= event.x <= box[2] and box[1] <= event.y <= box[3])

    def banner_family(self):
        """A serif font this computer has (the game's names are a serif), else the app's own."""
        if getattr(self, '_banner_family', None) is None:
            try:
                from tkinter import font as tkfont
                have = set(tkfont.families(self.canvas))
            except Exception:                            # noqa: BLE001
                have = set()
            self._banner_family = next((f for f in mi.BANNER_FONT if f in have), self.app.fonts.small[0])
        return self._banner_family

    def banner_at(self, event):
        for (x0, y0, x1, y1), banner, target in reversed(getattr(self, 'banner_boxes', [])):
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                return banner, target
        return None

    def draw_links(self, view, floor):
        """Buttons that open the map the game moves on to (map_pins links): the game's exit arrow
        and the name of the map."""
        self.draw_banners(view)
        self.link_boxes = []
        age = self.age.get()
        for index, link in enumerate(self.pins.links_on(self.link_map())):
            if link.get('floor') and floor and link['floor'] != floor:
                continue
            if mm.link_ages(link) not in ('both', age):       # a child-only or adult-only link
                continue
            angle = link.get('angle', 0)
            arrow = self.ui_photo(('arrow', 26, angle), lambda: turned(self.art('MapIconArrow_00', (26, 26)), angle))
            shadow = self.ui_photo(('arrow-sh', 30, angle), lambda: turned(
                self.art('MapIconArrowSh_00', (30, 30), (0, 0, 0, 150)), angle))
            x, y = view.to_screen(link['x'], link['z'])
            item = self.canvas.create_text(x + (14 if arrow else 0), y, text=('' if arrow else '➜ ') + self.label_of(self.for_age(link['to'])),
                                           fill='#fff4d6', font=(self.app.fonts.small[0], 9, 'bold'))
            x0, y0, x1, y1 = self.canvas.bbox(item) or (x - 40, y - 8, x + 40, y + 8)
            box = (x0 - (34 if arrow else 7), y0 - 5, x1 + 8, y1 + 5)
            back = self.canvas.create_rectangle(*box, fill='#3a2615', outline='#c9a25a', width=2)
            self.canvas.tag_lower(back, item)
            if arrow:
                if shadow:
                    self.canvas.create_image(box[0] + 16, (box[1] + box[3]) / 2 + 1, image=shadow)
                self.canvas.create_image(box[0] + 15, (box[1] + box[3]) / 2, image=arrow)
            status = mm.map_status(self.shown(), self.states, self.for_age(link['to']), self.show_filler.get()) or 'cleared'
            if status:                      # grey: nothing there at this age                      # how much is left to get there, pinned to the button's end
                draw_square(self.canvas, box[2], box[1], SQUARE, status, self.icons.get())
            self.link_boxes.append((index, box, link))

    def art(self, name, size, colour=None, opacity=1.0):
        """Pause-screen art from the player's game, sized; masks are tinted with ``colour``."""
        from PIL import Image
        image = self.images().ui_image(name)
        if image is None:
            return None
        if colour is not None:
            return mi.tinted(image, colour, size, opacity)
        if name.startswith('Icon/'):                 # item icons keep their own proportions
            return image.convert('RGBA')
        return image.convert('RGBA').resize(size, Image.LANCZOS)

    def link_at(self, event):
        for index, (x0, y0, x1, y1), link in reversed(self.link_boxes):
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                return index, link
        return None

    def go_to(self, link):
        names = [name for name, _, _ in self.maps]
        to = self.for_age(link['to'])                     # the adult map of it with "Adult maps" on
        if to not in names:
            self.app.status.set(f'No check of this seed is on {self.label_of(to)}.')
            return
        if link.get('to_floor'):
            self.floor[to] = link['to_floor']
        self.select(names.index(to))

    def draw_floor_column(self, view, floor):
        """The dungeon's floors as a column on the left of the map, like the pause screen's."""
        self.floor_boxes = []
        if not floor or not self.floor_key:
            return
        x0, y0, width, height = 14, 14, 92, 40
        if self.current != WORLD:                        # below the "World Map" banner
            y0 += self.WORLD_BUTTON_HEIGHT + 4
        total = len(self.floor_key) * height + 28
        images = self.images()

        def panel():
            back, shape = images.ui_image('LocalMapFloorBg'), images.ui_image('LocalMapFloorBg_Mask')
            return mi.floor_panel(back, shape, (width, total)) if back is not None and shape is not None else None
        art = self.ui_photo(('floor-panel', width, total), panel)
        if art is not None:
            self.canvas.create_image(x0, y0, anchor='nw', image=art)
        else:
            self.canvas.create_rectangle(x0, y0, x0 + width, y0 + total, fill='#2a1d12', outline='#8a6a3a', width=2)
        size = (width - 6, height + 4)
        glow = self.ui_photo(('floor-glow',) + size, lambda: self.art('FloorTabBtnCursorGlow_00', size, (255, 205, 110, 255), 0.55))
        line = self.ui_photo(('floor-line',) + size, lambda: self.art('FloorTabBtnCursorLine_00', size, (255, 236, 170, 255), 0.35))
        for row, (name, label) in enumerate(self.floor_key):
            top = y0 + 14 + row * height
            box = (x0 + 6, top, x0 + width - 6, top + height - 6)
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            selected = name == floor
            if selected:
                if glow is not None and line is not None:
                    self.canvas.create_image(cx, cy, image=glow)
                    self.canvas.create_image(cx, cy, image=line)
                self.canvas.create_rectangle(*box, outline='#f2d48a', width=2)
            self.canvas.create_text(cx, cy, text=name, fill='#fff4d6' if selected else '#d8c49a',
                                    font=(self.app.fonts.small[0], 14 if selected else 12, 'bold'))
            if name in getattr(self, 'boss_floors', ()):     # the boss's floor: the game's boss icon on it
                bx = box[2] - 13                         # on the button, at its right side
                photo = self.icon_photo('boss', 20)
                if photo is not None:
                    self.canvas.create_image(bx, cy, image=photo)
                else:
                    self.canvas.create_oval(bx - 7, cy - 7, bx + 7, cy + 7, fill='#b8322a', outline='#2a1d12', width=2)
            self.floor_boxes.append((name, box))

    def floor_at(self, event):
        for name, (x0, y0, x1, y1) in self.floor_boxes:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                return name
        return None

    # ---- icons ---------------------------------------------------------------------------
    def icon_of(self, area, name, category=''):
        """The icon key of a check: set in the pin editor, else from its category and name."""
        icon = self.pins.get(area, name).get('icon')
        icon = mm.OLD_ICONS.get(icon, icon)
        return icon if icon in mm.ICONS else mm.default_icon(category, name)

    def marker_icon(self, marker):
        """A marker's icon: its check's, or the one most of its checks share."""
        icons = [self.icon_of(c.area, c.name, c.category) for c in marker.checks]
        if not icons:
            return 'chest' if marker.name else 'square'
        return max(dict.fromkeys(icons), key=icons.count)

    def icon_photo(self, icon, size, grey=False):
        """The game's own picture for ``icon`` (mm.ICONS), sized; greyed for a cleared check.
        None for the plain square, or while the art is being read from the game."""
        if isinstance(icon, str) and icon.startswith(item_picker.PREFIX):
            return self.picker_photo(icon[len(item_picker.PREFIX):], size, grey)
        art = mm.ICONS.get(icon, (None, None))[1]
        if not art:
            return None

        def make():
            from PIL import ImageEnhance
            first, corner = (art, None) if isinstance(art, str) else art
            image = self.art(first, (size, size))
            if image is None:
                return None
            image = fitted(image, size)
            if corner:                               # a chest with its boss key in the corner
                small = self.art(corner, (size, size))
                if small is None:
                    return None
                small = fitted(small, round(size * 0.6))
                image.alpha_composite(small, (size - small.width, size - small.height))
            if not grey:
                return image
            alpha = image.getchannel('A')                # done: the same icon in grey tones
            image = ImageEnhance.Brightness(ImageEnhance.Color(image).enhance(0.0)).enhance(0.8)
            image = ImageEnhance.Contrast(image).enhance(0.8)
            image.putalpha(alpha)
            return image
        return self.ui_photo(('icon', icon, size, grey), make)

    def picker_photo(self, key, size, grey=False):
        """An item of the item picker (item_picker key), sized; greyed for a collected check.
        None while the game's icon is being read."""
        def make():
            from PIL import ImageEnhance
            if key.startswith('shape:'):
                image = item_picker.drawn(key, size)
            else:
                image = self.art(key, (size, size))
                if image is None:
                    return None
                image = fitted(image, size)
            if grey:
                alpha = image.getchannel('A')
                image = ImageEnhance.Brightness(ImageEnhance.Color(image).enhance(0.0)).enhance(0.8)
                image.putalpha(alpha)
            return image
        return self.ui_photo(('picker', key, size, grey), make)

    def check_icon(self, check):
        """A check's icon in the card: the item the player picked for it, else its own."""
        key = item_picker.item_of(self.notes.get(check.id))
        if key:
            return item_picker.PREFIX + key
        if mm.is_inspectable(check.category, check.name):   # not set yet: a plain blue square (Ryan, 01/12)
            return UNSET
        return self.icon_of(check.area, check.name, check.category)

    def draw_tile(self, canvas, x, y, size, status, icon):
        """One check in the card or the pinned column: the game's icon (greyed once done), or the
        plain status square when it has no icon. With the accessibility icons, the status shape
        sits in the icon's corner."""
        if icon == UNSET:                             # an inspectable check with no item set yet
            draw_square(canvas, x, y, size - 4, status, self.icons.get())
            return
        photo = self.icon_photo(icon, size, grey=status == 'cleared')
        if photo is None:
            draw_square(canvas, x, y, size if icon != 'square' else min(size, SQUARE), status, self.icons.get())
            return
        half = size / 2
        canvas.create_image(x, y, image=photo)        # just the icon: greyed once the check is done
        if self.icons.get():
            draw_square(canvas, x + half - 4, y + half - 4, 9, status, True)

    def checks_left(self, marker):
        """How many checks of a group (several checks on one marker) are not marked done; 0 for a
        single check."""
        if len(marker.checks) < 2:
            return 0
        return sum(1 for check in marker.checks if not self.states.get(check.id, {}).get('completed'))

    def draw_marker(self, marker, view):
        x, y = view.to_screen(marker.x, marker.z)
        size = SQUARE                          # on the map: the status square (icons are in the card)
        picked = item_picker.item_of(self.notes.get(marker.checks[0].id)) if len(marker.checks) == 1 else None
        photo = self.picker_photo(picked, TILE - 4, grey=marker.status == 'cleared') if picked else None
        if photo is not None:                  # an item the player picked: its icon on a tile of the status
            size = TILE
            draw_square(self.canvas, x, y, size, marker.status, False)
            self.canvas.create_image(x, y, image=photo)
            if self.icons.get():
                draw_square(self.canvas, x + size / 2 - 3, y + size / 2 - 3, 9, marker.status, True)
        else:
            draw_square(self.canvas, x, y, size, marker.status, self.icons.get())
        if marker.by_hand:                     # no save flag here: only a click clears it
            r = 3
            cx, cy = x - size / 2, y - size / 2
            self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill='#ffffff', outline='#1f2a24')
        left = self.checks_left(marker)
        if left:                               # groups: the checks not done yet (none: no badge)
            text = str(left)
            r = 7 if len(text) == 1 else 9     # a round badge on the square's top-right corner
            bx, by = x + size / 2, y - size / 2
            photo = self.ui_photo(('count_badge', r), lambda: count_badge(r))   # smooth edges
            if photo is not None:
                self.canvas.create_image(bx + 0.5, by + 0.5, image=photo)
            else:
                self.canvas.create_oval(bx - r, by - r, bx + r, by + r, fill='#fff4d6', outline='#1f2a24', width=1.5)
            self.canvas.create_text(bx, by, text=text, fill='#000000',
                                    font=(self.app.fonts.small[0], 8 if len(text) > 1 else 9, 'bold'))
        if any(c.id in self.pinned_ids for c in marker.checks):   # pinned: a push pin on its corner
            photo = self.ui_photo(('map_pin', 15), lambda: map_pin(15))
            if photo is not None:
                self.canvas.create_image(x + size / 2 + 1, y - size / 2 - 1, image=photo)
        written = ([self.group_note(marker)] if len(marker.checks) > 1 else []) + [
            note for note in marker.notes.values() if not item_picker.item_of(note)]
        written = [w for w in dict.fromkeys(written) if w]
        if written:
            text = ', '.join(written)
            small = self.app.fonts.small
            self.canvas.create_text(x, y + size / 2 + 2, anchor='n', text=text, fill='#000000',
                                    font=(small[0], small[1], 'bold'))

    # ---- spots: game places still to name (pin editor) ----------------------------------------
    def open_spots(self):
        """This map's spots that no check stands on yet."""
        if not self.current:
            return []
        taken = [(p.get('x'), p.get('z')) for row in self.shown() for p in row.get('places') or ()
                 if self.into.get(p.get('map'), p.get('map')) == self.current]
        result = []
        for spot in self.spots:
            if self.into.get(spot['map'], spot['map']) != self.current:
                continue
            if any(abs(spot['x'] - x) < 0.5 and abs(spot['z'] - z) < 0.5 for x, z in taken):
                continue
            result.append(spot)
        return result

    def draw_spots(self, view):
        """Pin editor: the game's Gold Skulltulas that no check is on yet, as faint skulls to
        right-click and name."""
        self.spot_boxes = []
        if not self.editing.get():
            return
        photo = self.icon_photo('skulltula', 16, grey=True)
        for spot in self.open_spots():
            x, y = view.to_screen(spot['x'], spot['z'])
            if photo is not None:
                self.canvas.create_image(x, y, image=photo)
            else:
                self.canvas.create_oval(x - 6, y - 6, x + 6, y + 6, outline='#f2c94c', dash=(2, 2))
            self.spot_boxes.append(((x - 9, y - 9, x + 9, y + 9), spot))

    def spot_at(self, event):
        for (x0, y0, x1, y1), spot in self.spot_boxes:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                return spot
        return None

    def snapped(self, sx, sy):
        """A point of the map, moved onto a spot within reach (pin editor): (x, z, spot id or None)."""
        view = self.view()
        for spot in self.open_spots():
            x, y = view.to_screen(spot['x'], spot['z'])
            if abs(sx - x) <= 12 and abs(sy - y) <= 12:
                return spot['x'], spot['z'], spot['id']
        return (*view.to_world(sx, sy), None)

    def spot_menu(self, spot, event):
        """Pin editor: name a spot with one of its area's Gold Skulltulas still without a place."""
        placed = {row.get('name') for row in self.shown() if row.get('places')}
        names = [n for n in spot['candidates'] if n not in placed]
        menu = tk.Menu(self.canvas, tearoff=False)
        menu.add_command(label='Gold Skulltula of the game', state='disabled')
        sub = tk.Menu(menu, tearoff=False)
        for name in names:
            sub.add_command(label=name, command=lambda n=name: self.name_spot(spot, n))
        if not names:
            sub.add_command(label='(every Gold Skulltula of this area has a place)', state='disabled')
        menu.add_cascade(label='This one is', menu=sub)
        menu.tk_popup(event.x_root, event.y_root)

    def name_spot(self, spot, name):
        floor = self.floor.get(self.current) if self.floor_list() else None
        self.pins.set(spot['area'], name, maps=[self.current], x=spot['x'], z=spot['z'], floor=floor, spot=spot['id'])
        self.save_pins()
        self.reload()

    # ---- hover card ----------------------------------------------------------------------
    def draw_card(self, marker, view):
        """The card beside a hovered marker: its name, the note and pin buttons, and each check's
        icon side by side (click one: tick it; right-click: note the item seen there)."""
        canvas, colors, fonts = self.canvas, self.app.colors, self.app.fonts
        x, y = view.to_screen(marker.x, marker.z)
        bold = (fonts.small[0], max(fonts.small[1], 9) + 1, 'bold')
        title = canvas.create_text(0, 0, anchor='nw', text=marker.title(), fill=colors['text'], font=bold)
        tx0, ty0, tx1, ty1 = canvas.bbox(title)
        gap, pad, button = 4, 8, 20
        tiles = max(len(marker.checks), 1)
        width = max(tx1 - tx0 + 2 * button + 3 * gap + 2 * pad, tiles * (CARD_TILE + gap) - gap + 2 * pad, 170)
        hovered = next((c for c in marker.checks if c.id == self.card_tile), None)
        if hovered is None and len(marker.checks) == 1:
            hovered = marker.checks[0]
        lines = []                             # the colours tell the status: only names and notes here
        group_note = self.group_note(marker)
        if group_note:
            lines.append(f'Note: {group_note}')
        if hovered is not None:
            parts = [mm.shown_name(hovered.name)] if len(marker.checks) > 1 else []
            if marker.notes.get(hovered.id):
                note = marker.notes[hovered.id]
                parts.append(f'Item: {item_picker.label_of(note)}' if item_picker.item_of(note) else f'Note: {note}')
            if parts:
                lines.append(' · '.join(parts))
        footer = '\n'.join(lines)
        footer_item, footer_height = None, 0
        if footer:                             # measured as wrapped, so the card grows downward for it
            footer_item = canvas.create_text(0, 0, anchor='nw', text=footer, fill='#000000',
                                             font=(fonts.small[0], fonts.small[1], 'bold'), width=width - 2 * pad)
            fx0, fy0, fx1, fy1 = canvas.bbox(footer_item) or (0, 0, 0, 16 * len(lines))
            footer_height = fy1 - fy0
        height = pad + (ty1 - ty0) + 11 + CARD_TILE + (6 + footer_height + 6 if footer else pad)
        left = x + TILE / 2 + 1
        if left + width > view.width - 4:                        # keep it on screen
            left = x - TILE / 2 - 1 - width
        top = min(max(y - TILE / 2 - 4, 4), max(view.height - height - 4, 4))
        back = canvas.create_rectangle(left, top, left + width, top + height, fill=colors['surface'],
                                       outline=colors['line_strong'])
        canvas.tag_lower(back, title)
        canvas.coords(title, left + pad, top + pad - 2)
        boxes = []
        pinned = self.is_pinned(marker)
        noted = bool(marker.notes) or bool(group_note)
        for index, (kind, action, on) in enumerate((('pencil', 'note', noted), ('pin', 'pin', pinned))):
            bx1 = left + width - pad - index * (button + gap)
            box = (bx1 - button, top + pad - 4, bx1, top + pad - 4 + button)
            colour = '#f2c94c' if on else colors['text']
            photo = self.ui_photo(('glyph', kind, button - 4, colour, on), lambda: glyph(kind, button - 4, colour, on))
            if photo is not None:
                canvas.create_image((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, image=photo)
            else:                                        # no PIL: a plain letter
                canvas.create_text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, text='N' if kind == 'pencil' else 'P',
                                   fill=colour, font=fonts.small)
            boxes.append((box, action))
        rule_y = top + pad + (ty1 - ty0) + 3                    # the header line under the name
        canvas.create_line(left + pad, rule_y, left + width - pad, rule_y, fill=colors['line_strong'])
        row_y = top + pad + (ty1 - ty0) + 11 + CARD_TILE / 2
        tile_boxes = []
        for index, check in enumerate(marker.checks):
            cx = left + pad + CARD_TILE / 2 + index * (CARD_TILE + gap)
            self.draw_tile(canvas, cx, row_y, CARD_TILE, marker.statuses[check.id], self.check_icon(check))
            if check.id == self.card_tile:
                canvas.create_rectangle(cx - CARD_TILE / 2 - 2, row_y - CARD_TILE / 2 - 2,
                                        cx + CARD_TILE / 2 + 2, row_y + CARD_TILE / 2 + 2, outline='#f2c94c', width=2)
            tile_boxes.append(((cx - CARD_TILE / 2, row_y - CARD_TILE / 2, cx + CARD_TILE / 2, row_y + CARD_TILE / 2), check))
        if not marker.checks:
            canvas.create_text(left + pad, row_y, anchor='w', text='Empty group: drag checks onto it',
                               fill=colors['muted'] if 'muted' in colors else colors['text'], font=fonts.small)
        if footer_item is not None:            # below the icons, never over them
            canvas.coords(footer_item, left + pad, row_y + CARD_TILE / 2 + 6)
            canvas.tag_lower(back, title)       # the card under both texts: under the title, made first
        # The card touches its marker, so the pointer can move from one to the other.
        self.card = {'box': (min(left, x - TILE / 2), top, max(left + width, x + TILE / 2), top + height),
                     'marker': marker, 'buttons': boxes, 'tiles': tile_boxes}

    def card_at(self, event):
        """What the pointer is on in the hover card: ('button', action), ('tile', check),
        ('card', None) or None (outside the card)."""
        if not self.card:
            return None
        x0, y0, x1, y1 = self.card['box']
        if not (x0 <= event.x <= x1 and y0 <= event.y <= y1):
            return None
        for (bx0, by0, bx1, by1), action in self.card['buttons']:
            if bx0 <= event.x <= bx1 and by0 <= event.y <= by1:
                return 'button', action
        for (bx0, by0, bx1, by1), check in self.card['tiles']:
            if bx0 <= event.x <= bx1 and by0 <= event.y <= by1:
                return 'tile', check
        return 'card', None

    def card_note(self, marker, event=None):
        """The card's note button: a check's note, or one note for the whole group."""
        if len(marker.checks) == 1:
            self.ask_note(marker.checks[0])
            return
        text = simpledialog.askstring(marker.title(), 'Note:', initialvalue=self.group_note(marker) or '',
                                      parent=self.canvas)
        if text is not None:
            self.set_group_note([c.id for c in marker.checks], text)

    # Group notes: one note for checks standing together, kept per seed like the pinned column.
    @staticmethod
    def group_key(ids):
        return ','.join(sorted(ids))

    def group_notes(self):
        state = getattr(self.app, 'app_state', {}) or {}
        return dict((state.get('map_group_notes') or {}).get(self.seed_key(), {}))

    def group_note(self, marker_or_ids):
        ids = [c.id for c in marker_or_ids.checks] if hasattr(marker_or_ids, 'checks') else list(marker_or_ids)
        return self.group_notes().get(self.group_key(ids), '') if len(ids) > 1 else ''

    def set_group_note(self, ids, text):
        if not self.seed_key() or not hasattr(self.app, 'write_app_state'):
            self.app.status.set('Notes are kept per seed: load a seed in the tracker first.')
            return
        notes = self.group_notes()
        text = text.strip()
        if text:
            notes[self.group_key(ids)] = text
        else:
            notes.pop(self.group_key(ids), None)
        every = dict((getattr(self.app, 'app_state', {}) or {}).get('map_group_notes') or {})
        if notes:
            every[self.seed_key()] = notes
        else:
            every.pop(self.seed_key(), None)
        self.app.write_app_state(map_group_notes=every)
        self.draw()

    # ---- pinned column -------------------------------------------------------------------
    def seed_key(self):
        return str(getattr(getattr(self.app, 'tracker', None), 'seed_id', '') or '')

    def pinned_entries(self):
        """This seed's pinned entries: [{'title', 'ids', 'map'}], in the order pinned."""
        state = getattr(self.app, 'app_state', {}) or {}
        return [dict(e) for e in (state.get('map_pinned') or {}).get(self.seed_key(), [])]

    def write_pinned(self, entries):
        if not self.seed_key() or not hasattr(self.app, 'write_app_state'):
            return
        every = dict((getattr(self.app, 'app_state', {}) or {}).get('map_pinned') or {})
        if entries:
            every[self.seed_key()] = entries
        else:
            every.pop(self.seed_key(), None)
        self.app.write_app_state(map_pinned=every)

    def is_pinned(self, marker):
        ids = sorted(c.id for c in marker.checks)
        return bool(ids) and any(sorted(e['ids']) == ids for e in self.pinned_entries())

    def toggle_pin(self, marker):
        if not self.seed_key():
            self.app.status.set('Pins are kept per seed: load a seed in the tracker first.')
            return
        ids = sorted(c.id for c in marker.checks)
        entries = self.pinned_entries()
        kept = [e for e in entries if sorted(e['ids']) != ids]
        if len(kept) == len(entries) and ids:
            kept.append({'title': marker.title(), 'ids': ids, 'map': self.current})
        self.write_pinned(kept)
        self.draw()

    def draw_pinned(self):
        """The pinned column: each pinned check or group with its icons (click an icon: tick it;
        click the name: open its map; ×: unpin)."""
        canvas = self.pinned_canvas
        canvas.delete('all')
        self.pinned_boxes = []
        colors, fonts = self.app.colors, self.app.fonts
        width = max(canvas.winfo_width(), 200)
        entries = self.pinned_entries()
        if not entries:
            canvas.create_text(10, 10, anchor='nw', width=width - 20, fill=colors['text'], font=fonts.small,
                               text='Pin a check or a group with ☆ on its card, and it stays here, with its state.')
            canvas.configure(scrollregion=(0, 0, width, 60))
            return
        by_id = {row['id']: row for row in self.rows}
        bold = (fonts.small[0], max(fonts.small[1], 9), 'bold')
        y, gap, per_row = 8, 4, max(1, int((width - 16 + 4) // (CARD_TILE + 4)))
        for entry in entries:
            rows = [by_id[i] for i in entry['ids'] if i in by_id]
            title = canvas.create_text(10, y, anchor='nw', text=mm.shown_name(entry['title']), fill=colors['text'], font=bold,
                                       width=width - 40)
            x0, y0, x1, y1 = canvas.bbox(title)
            self.pinned_boxes.append(((x0, y0, x1, y1), 'open', entry))
            cross = canvas.create_text(width - 12, y, anchor='ne', text='×', fill=colors['text'],
                                       font=(fonts.small[0], 12))
            self.pinned_boxes.append((canvas.bbox(cross), 'unpin', entry))
            y = y1 + 6
            for index, row in enumerate(rows):
                cx = 10 + CARD_TILE / 2 + (index % per_row) * (CARD_TILE + gap)
                cy = y + CARD_TILE / 2 + (index // per_row) * (CARD_TILE + gap)
                picked = item_picker.item_of(self.notes.get(row['id']))
                status = mm.check_status(row, self.states.get(row['id'], {}),
                                         () if picked else mm.INSPECTABLE)
                area = next((p.get('area') for p in row.get('places') or () if p.get('area')), '')
                if picked:
                    icon = item_picker.PREFIX + picked
                elif mm.is_inspectable(row.get('category'), row.get('name')):
                    icon = UNSET                         # not set yet: a plain blue square
                else:
                    icon = self.icon_of(area, row.get('name', ''), row.get('category', ''))
                self.draw_tile(canvas, cx, cy, CARD_TILE, status, icon)
                self.pinned_boxes.append(((cx - CARD_TILE / 2, cy - CARD_TILE / 2, cx + CARD_TILE / 2, cy + CARD_TILE / 2),
                                          'tick', row))
            if not rows:
                canvas.create_text(10, y, anchor='nw', text='Not in this seed', fill=colors['text'], font=fonts.small)
            lines = max(1, (len(rows) + per_row - 1) // per_row)
            y += lines * (CARD_TILE + gap) + 2
            group_note = self.group_note(entry['ids'])
            if group_note:                               # the group's own note
                item = canvas.create_text(10, y, anchor='nw', text=f'Note: {group_note}', fill='#000000',
                                          width=width - 20, font=(fonts.small[0], fonts.small[1], 'bold'))
                y = canvas.bbox(item)[3] + 3
            for row in rows:                             # the notes of the pinned checks
                note = self.notes.get(row['id'])
                if not note:
                    continue
                note = item_picker.label_of(note)
                text = f'Note: {note}' if len(rows) == 1 else f'{mm.shown_name(row.get("name", ""))} · Note: {note}'
                item = canvas.create_text(10, y, anchor='nw', text=text, fill='#000000', width=width - 20,
                                          font=(fonts.small[0], fonts.small[1], 'bold'))
                y = canvas.bbox(item)[3] + 3
            y += 8
            canvas.create_line(8, y - 5, width - 8, y - 5, fill=colors['line'])
        canvas.configure(scrollregion=(0, 0, width, y))

    def pinned_at(self, event):
        x, y = self.pinned_canvas.canvasx(event.x), self.pinned_canvas.canvasy(event.y)
        for (x0, y0, x1, y1), action, value in reversed(self.pinned_boxes):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return action, value
        return None

    def on_pinned_motion(self, event):
        hit = self.pinned_at(event)
        self.pinned_canvas.configure(cursor='hand2' if hit else '')
        if hit and hit[0] == 'tick':
            self.app.status.set(mm.shown_name(hit[1].get('name')) or hit[1]['id'])

    def on_pinned_click(self, event, ticks_only=False):
        hit = self.pinned_at(event)
        if hit is None or (ticks_only and hit[0] != 'tick'):
            return
        action, value = hit
        if action == 'tick':
            self.toggle(value['id'])
        elif action == 'unpin':
            self.write_pinned([e for e in self.pinned_entries() if e != value])
            self.draw()
        elif action == 'open':
            names = [name for name, _, _ in self.maps]
            target = self.for_age(value.get('map') or '')
            if target in names:
                self.select(names.index(target))

    def on_pinned_wheel(self, event):
        delta = -1 if (getattr(event, 'delta', 0) > 0 or getattr(event, 'num', 0) == 4) else 1
        self.pinned_canvas.yview_scroll(delta, 'units')

    def draw_legend(self):
        legend = self.legend
        if legend is None:
            return
        legend.delete('all')
        totals = mm.counts(self.found)
        x = 8
        for status in mm.STATUSES:
            draw_square(legend, x + 7, 12, 13, status, self.icons.get())
            label = f'{mm.LABELS[status]} {totals.get(status, 0)}'
            item = legend.create_text(x + 18, 12, anchor='w', text=label, fill=self.app.colors['text'],
                                      font=self.app.fonts.small)
            x = legend.bbox(item)[2] + 16
        legend.create_oval(x + 4, 9, x + 10, 15, fill='#ffffff', outline='#1f2a24')
        legend.create_text(x + 16, 12, anchor='w', text='Tick by hand (no save flag)',
                           fill=self.app.colors['text'], font=self.app.fonts.small)

    def fill_side(self):
        """Checks of the area shown that stand nowhere on a map (NPC gifts, songs, rewards…)."""
        selected = self.side.selection()
        self.side.delete(*self.side.get_children())
        if not self.current:
            return
        rows = self.shown()
        area = self.map_area()
        own = [row for row in rows if not row.get('places') and mm.home_area(row.get('zone')) == area]
        if not own and not any(row.get('zone') == area for row in rows):
            # A map whose area is no zone of the tracker: fall back on the regions drawn here.
            regions = {row.get('region') for row in self.rows for place in row.get('places') or ()
                       if place.get('map') == self.current}
            own = [row for row in rows if not row.get('places') and row.get('region') in regions]
        for row in own:
            if mm.is_filler_only(row) and not self.show_filler.get():
                continue
            status = mm.check_status(row, self.states.get(row['id'], {}))
            self.side.insert('', 'end', iid=row['id'], text=mm.shown_name(row.get('name')) or row['id'],
                             values=(mm.LABELS[status],), tags=(status,))
        if selected and self.side.exists(selected[0]):
            self.side.selection_set(selected[0])

    # ---- pointer -------------------------------------------------------------------------
    def marker_at(self, event):
        if not self.current:
            return None
        return mm.hit(self.found, self.view(), event.x, event.y, SQUARE)

    def set_hover(self, marker):
        same = (marker is None and self.hover is None) or (
            marker is not None and self.hover is not None and marker.checks == self.hover.checks
            and marker.name == self.hover.name)
        if not same:
            self.hover, self.card_tile = marker, None
            self.draw()

    def on_motion(self, event):
        if self.drag is None:
            inside = self.card_at(event)
            if inside is not None:                     # on the hover card: it stays
                tile = inside[1].id if inside[0] == 'tile' else None
                if tile != self.card_tile:
                    self.card_tile = tile
                    self.draw()
                if self.placing is None:
                    self.canvas.configure(cursor='hand2' if inside[0] in ('button', 'tile') else 'arrow')
                return
            marker = self.marker_at(event)
            self.set_hover(marker)
            button = (marker is not None or self.floor_at(event) is not None or self.link_at(event) is not None
                      or self.on_world_button(event) or self.on_title(event)
                      or (not self.editing.get() and (self.banner_at(event) or (None, None))[1] is not None))
            if self.placing is None:                   # placing a listed check keeps its own cursor
                self.canvas.configure(cursor='hand2' if button else 'crosshair')

    def on_press(self, event):
        self.drag = (event.x, event.y, False)
        self.link_drag = self.group_drag = None
        if self.lining and self.editing.get() and self.lining_click(event):
            self.drag = None
            return
        inside = self.card_at(event)
        if inside is not None and not (self.editing.get() and inside[0] == 'card'):
            self.drag = None
            marker = self.card['marker']
            if inside == ('button', 'note'):
                self.card_note(marker, event)
            elif inside == ('button', 'pin'):
                self.toggle_pin(marker)
            elif inside[0] == 'tile' and not self.editing.get():
                self.toggle(inside[1].id)
            return
        floor = self.floor_at(event)
        if floor is not None:
            self.drag = None
            self.set_floor(floor)
            return
        if self.on_world_button(event):                          # the "World Map" banner
            self.drag = None
            self.select([name for name, _, _ in self.maps].index(WORLD))
            return
        if self.on_title(event):                                 # the area's name: fit the map
            self.drag = None
            self.fit()
            return
        banner = None if self.editing.get() else self.banner_at(event)
        if banner is not None and banner[1] is not None:         # a world map name: open the area
            self.drag = None
            self.select([name for name, _, _ in self.maps].index(banner[1]))
            return
        link = self.link_at(event)
        if link is not None:
            if self.editing.get():
                self.link_drag = link[0]                     # drag it, or a click does nothing
            else:
                self.drag = None
                self.go_to(link[1])
            return
        if self.editing.get() and self.linking is not None:      # the click on the twin's pin
            row, self.linking = self.linking, None
            self.canvas.configure(cursor='crosshair')
            self.drag = None
            marker = self.marker_at(event)
            if marker is None or len(marker.checks) != 1:
                self.app.status.set('No single check there: nothing linked.')
                return
            target = next((r for r in self.rows if r['id'] == marker.checks[0].id), {})
            if target.get('logic') not in ('junk', None) and not target.get('twin'):
                self.app.status.set(f'{marker.checks[0].name} is already linked to the logic: nothing to merge.')
                return
            self.twins.link(row.get('name'), marker.checks[0].name)
            self.twins.save()
            self.app.status.set(f'{row.get("name")} is now listed once, as {marker.checks[0].name}.')
            if hasattr(self.app, 'relink_twins'):
                self.app.relink_twins()
            return
        if self.editing.get() and self.placing is not None:      # the click that places a listed check
            row, self.placing = self.placing, None
            self.canvas.configure(cursor='crosshair')
            self.place(row, event.x, event.y)
            self.drag = None
            return
        if self.editing.get():
            marker = self.marker_at(event)
            if marker is not None and marker.group is not None:     # move the whole group
                self.group_drag, self.pin_drag = marker.group, None
                return
            self.pin_drag = marker.checks[0] if marker is not None else None
            if self.pin_drag is not None:                          # to undo the move if dropped in a group
                self.drag_start = self.pins.get(self.pin_drag.area, self.pin_drag.name)

    def on_drag(self, event):
        if self.drag is None or not self.current:
            return
        x0, y0, moved = self.drag
        if not moved and abs(event.x - x0) + abs(event.y - y0) < 5:
            return                                           # still a click
        view = self.view()
        if self.link_drag is not None:                       # pin editor: move this link
            x, z = view.to_world(event.x, event.y)
            self.pins.move_link(self.link_map(), self.link_drag, x, z)
            self.drag = (event.x, event.y, True)
            self.draw()
            return
        if self.group_drag is not None:                      # pin editor: move this group
            x, z = view.to_world(event.x, event.y)
            self.pins.move_group(self.link_map(), self.group_drag, x, z)
            self.drag = (event.x, event.y, True)
            self.hover = None
            self.draw()
            return
        if self.pin_drag is not None:                        # pin editor: move this check
            x, z = view.to_world(event.x, event.y)
            # On a dungeon map it stays on the floor shown: without one, its height put it
            # back on another floor and it vanished from under the mouse (Volvagia, 01/12).
            floor = self.floor.get(self.current) if self.floor_list() else None
            self.pins.set(self.pin_drag.area, self.pin_drag.name, x=x, z=z, **({'floor': floor} if floor else {}))
            self.drag = (event.x, event.y, True)
            self.hover = None
            self.draw()
            return
        view.pan_x += event.x - x0
        view.pan_y += event.y - y0
        self.drag = (event.x, event.y, True)
        self.hover = None
        self.draw()

    def on_release(self, event):
        drag, self.drag = self.drag, None
        moved_pin, self.pin_drag = self.pin_drag, None
        moved_link, self.link_drag = self.link_drag, None
        moved_group, self.group_drag = self.group_drag, None
        if (moved_link is not None or moved_group is not None) and drag is not None and drag[2]:
            self.save_pins()
            return
        if moved_pin is not None and drag is not None and drag[2]:
            target = next((m for m in self.found if m.group is not None and m is not self.marker_with(moved_pin)
                           and self.near(m, event)), None)
            if target is not None:                           # dropped on a group: into it, place unchanged
                start, self.drag_start = self.drag_start or {}, None
                self.pins.reset(moved_pin.area, moved_pin.name)
                if start:
                    self.pins.set(moved_pin.area, moved_pin.name, **start)
                self.pins.add_to_group(self.link_map(), target.group, moved_pin.area, moved_pin.name)
                self.app.status.set(f'{moved_pin.name} is now in {target.name}.')
            self.save_pins()
            self.draw()
            return
        if self.editing.get() or drag is None or drag[2]:
            return
        marker = self.marker_at(event)
        if marker is None:
            return
        if len(marker.checks) == 1:
            self.toggle(marker.checks[0].id)
        else:
            menu = tk.Menu(self.canvas, tearoff=False)
            for check in marker.checks:
                done = marker.statuses[check.id] == 'cleared'
                menu.add_command(label=('✓ ' if done else '    ') + mm.shown_name(check.name),
                                 command=lambda ident=check.id: self.toggle(ident))
            menu.tk_popup(event.x_root, event.y_root)

    def marker_with(self, check):
        return next((m for m in self.found if check in m.checks), None)

    def near(self, marker, event):
        x, y = self.view().to_screen(marker.x, marker.z)
        return abs(event.x - x) <= TILE and abs(event.y - y) <= TILE

    def on_menu(self, event):
        if self.editing.get():
            spot = self.spot_at(event)
            if spot is not None and self.marker_at(event) is None:
                self.spot_menu(spot, event)
                return
        inside = self.card_at(event)
        if inside is not None and not self.editing.get():
            if inside[0] == 'tile':                      # right-click an icon: tick it too
                if mm.is_inspectable(inside[1].category, inside[1].name):   # a shop shelf: pick its item too
                    self.item_menu(inside[1], event)
                else:
                    self.toggle(inside[1].id)
            return                                       # notes: only with the note button
        if self.editing.get() and self.current:
            link = self.link_at(event)
            if link is not None:
                self.link_menu(link, event)
                return
        marker = self.marker_at(event)
        if marker is None:
            if self.editing.get() and self.current:
                self.add_link_menu(event)
            return
        if self.editing.get():
            if marker.group is not None:
                self.group_menu(marker, event)
            else:
                self.pin_menu(marker.checks[0], event)
            return
        if len(marker.checks) == 1:                      # right-click a square: tick it (notes: the card's button)
            check = marker.checks[0]
            if mm.is_inspectable(check.category, check.name):   # a shop shelf…: what is on it, too
                self.item_menu(check, event)
                return
            self.toggle(check.id)

    # ---- pin editor ----------------------------------------------------------------------
    def pin_menu(self, check, event):
        menu = tk.Menu(self.canvas, tearoff=False)
        menu.add_command(label=mm.shown_name(check.name), state='disabled')
        fix = self.pins.get(check.area, check.name)
        added = bool(fix.get('maps'))                     # placed by hand: no game position to go back to
        menu.add_command(label='Take off the map (back to the list)' if added else 'Reset to the game position',
                         state='normal' if fix else 'disabled', command=lambda: self.change_pin(check, reset=True))
        floors = self.floor_list()
        if floors:
            sub = tk.Menu(menu, tearoff=False)
            for name in reversed(floors):
                mark = '✓ ' if fix.get('floor') == name else '    '
                sub.add_command(label=mark + name, command=lambda n=name: self.change_pin(check, floor=n))
            sub.add_command(label='Worked out (no floor set)', command=lambda: self.change_pin(check, floor=None))
            menu.add_cascade(label='Show on floor', menu=sub)
        if not added:
            menu.add_command(label='Hide from the map (list it beside the map)',
                             command=lambda: self.change_pin(check, hidden=True))
        menu.add_cascade(label='Icon', menu=self.icon_menu(menu, check))
        ages = tk.Menu(menu, tearoff=False)              # which age switch position shows the check
        choices = (('both', 'Both maps'), ('child', 'Child map only'), ('adult', 'Adult map only'))
        if fix.get('maps'):                               # placed by hand: both unless set
            now = fix.get('age') or 'both'
        else:                                             # the game's place: its own ages unless set
            now = fix.get('age')
            ages.add_command(label=('● ' if not now else '    ') + 'As in the game',
                             command=lambda: self.change_pin(check, age=None))
        for age, label in choices:
            ages.add_command(label=('● ' if now == age else '    ') + label,
                             command=lambda a=age: self.change_pin(check, age=None if (a == 'both' and fix.get('maps')) else a))
        menu.add_cascade(label='Show on', menu=ages)
        row = next((r for r in self.rows if r['id'] == check.id), {})
        if row.get('twin_name') in self.twins.names:     # linked by hand: can be undone
            def unlink():
                self.twins.unlink(row['twin_name'])
                self.twins.save()
                if hasattr(self.app, 'relink_twins'):
                    self.app.relink_twins()
            menu.add_command(label=f'Not the same check as {row["twin_name"]}', command=unlink)
        groups = self.pins.groups_on(self.link_map())
        sub = tk.Menu(menu, tearoff=False)
        for index, group in enumerate(groups):
            sub.add_command(label=group['name'], command=lambda i=index: self.into_group(check, i))
        if groups:
            sub.add_separator()
        sub.add_command(label='New group here…', command=lambda: self.new_group(check))
        menu.add_cascade(label='Put in a group', menu=sub)
        menu.tk_popup(event.x_root, event.y_root)

    def icon_menu(self, parent, check):
        current = self.icon_of(check.area, check.name, check.category)
        chosen = self.pins.get(check.area, check.name).get('icon')
        sub = tk.Menu(parent, tearoff=False)
        for key, (label, _) in mm.ICONS.items():
            sub.add_command(label=('● ' if key == current else '    ') + label,
                            command=lambda k=key: self.change_pin(check, icon=k))
        sub.add_separator()
        sub.add_command(label='Automatic (from its kind)', state='normal' if chosen else 'disabled',
                        command=lambda: self.change_pin(check, icon=None))
        return sub

    def into_group(self, check, index):
        self.pins.add_to_group(self.link_map(), index, check.area, check.name)
        self.save_pins()
        self.draw()

    def new_group(self, check=None, x=None, z=None):
        """Pin editor: a new named group, at a check's place (with it inside) or at a point."""
        name = simpledialog.askstring('New group', 'Name of the group (shown on its card):', parent=self.canvas)
        if not name or not name.strip():
            return
        if check is not None:
            marker = self.marker_with(check)
            x, z = (marker.x, marker.z) if marker is not None else (check.x, check.z)
        floor = self.floor.get(self.current) if self.floor_list() else None
        index = self.pins.add_group(self.link_map(), name.strip(), x, z, floor)
        if check is not None:
            self.pins.add_to_group(self.link_map(), index, check.area, check.name)
        self.save_pins()
        self.draw()

    def group_menu(self, marker, event):
        index = marker.group
        menu = tk.Menu(self.canvas, tearoff=False)
        menu.add_command(label=marker.name, state='disabled')

        def rename():
            name = simpledialog.askstring('Rename group', 'New name:', initialvalue=marker.name, parent=self.canvas)
            if name and name.strip():
                self.pins.rename_group(self.link_map(), index, name.strip())
                self.save_pins()
                self.draw()
        menu.add_command(label='Rename…', command=rename)
        if marker.checks:
            icons = tk.Menu(menu, tearoff=False)
            out = tk.Menu(menu, tearoff=False)
            for check in marker.checks:
                icons.add_cascade(label=mm.shown_name(check.name), menu=self.icon_menu(icons, check))
                out.add_command(label=mm.shown_name(check.name), command=lambda c=check: (
                    self.pins.take_from_group(self.link_map(), c.area, c.name), self.save_pins(), self.draw()))
            menu.add_cascade(label='Icon of', menu=icons)
            menu.add_cascade(label='Take out of the group', menu=out)
        menu.add_command(label='Remove the group (its checks go back on the map)', command=lambda: (
            self.pins.remove_group(self.link_map(), index), self.save_pins(), self.draw()))
        menu.tk_popup(event.x_root, event.y_root)

    def link_menu(self, link, event):
        index, data = link
        menu = tk.Menu(self.canvas, tearoff=False)
        menu.add_command(label='Link to ' + self.label_of(self.for_age(data['to'])), state='disabled')
        menu.add_command(label='Go there', command=lambda: self.go_to(data))
        point = tk.Menu(menu, tearoff=False)
        for name, angle in DIRECTIONS:
            point.add_command(label=('● ' if data.get('angle', 0) == angle else '    ') + name, command=lambda a=angle: (
                self.pins.point_link(self.link_map(), index, a), self.save_pins(), self.draw()))
        menu.add_cascade(label='Point the arrow', menu=point)
        ages = tk.Menu(menu, tearoff=False)
        for age, label in (('both', 'Both ages'), ('child', 'Child map only'), ('adult', 'Adult map only')):
            ages.add_command(label=('● ' if mm.link_ages(data) == age else '    ') + label, command=lambda a=age: (
                self.pins.link_age(self.link_map(), index, a), self.save_pins(), self.draw()))
        menu.add_cascade(label='Show on', menu=ages)
        menu.add_command(label='Remove this link', command=lambda: (
            self.pins.remove_link(self.link_map(), index), self.save_pins(), self.draw()))
        menu.tk_popup(event.x_root, event.y_root)

    def add_link_menu(self, event):
        """Pin editor: right-click on the map, outside any pin: add a link to another map here."""
        x, z = self.view().to_world(event.x, event.y)
        floor = self.floor.get(self.current) if self.floor_list() else None
        menu = tk.Menu(self.canvas, tearoff=False)
        sub = tk.Menu(menu, tearoff=False)
        for name, label, _ in self.maps:
            if name != self.current:
                sub.add_command(label=label, command=lambda n=name: (
                    self.pins.add_link(self.link_map(), self.link_map(n), x, z, floor), self.save_pins(), self.draw()))
        menu.add_cascade(label='Add a link here to', menu=sub)
        menu.add_command(label='Add a group here…', command=lambda: self.new_group(x=x, z=z))
        if self.current != WORLD:
            pack = tk.Menu(menu, tearoff=False)
            has = self.custom().has(self.current)
            pack.add_command(label='Set picture…' if not has else 'Change picture…', command=self.set_picture)
            pack.add_command(label='Line the picture up', command=self.line_up, state='normal' if has else 'disabled')
            pack.add_command(label='Remove the picture', command=self.remove_picture,
                             state='normal' if has else 'disabled')
            pack.add_separator()
            pack.add_command(label='Export map pack…', command=self.export_pack,
                             state='normal' if self.custom().maps else 'disabled')
            menu.add_cascade(label='Map pack picture', menu=pack)
        menu.tk_popup(event.x_root, event.y_root)

    def change_pin(self, check, reset=False, **fields):
        if reset:
            self.pins.reset(check.area, check.name)
        else:
            self.pins.set(check.area, check.name, **fields)
        self.save_pins()
        self.reload()

    def on_side_menu(self, event):
        """Pin editor: put a listed check on the map, or bring a hidden one back."""
        if not self.editing.get() or not self.current:
            return
        ident = self.side.identify_row(event.y)
        row = next((r for r in self.rows if r['id'] == ident), None)
        if row is None:
            return
        hidden = [p.get('area') for p in row.get('places') or ()
                  if self.pins.get(p.get('area'), row.get('name')).get('hidden')]
        menu = tk.Menu(self.side, tearoff=False)
        if not hidden:
            def start():
                self.placing = row
                self.canvas.configure(cursor='plus')
                self.app.status.set(f'Click on the map where {row.get("name")} is.')
            menu.add_command(label='Put on this map (then click where it is)', command=start)
            if str(row['id']).startswith('ap#'):
                def link():
                    self.linking = row
                    self.canvas.configure(cursor='plus')
                    self.app.status.set(f'Click the pin that is the same check as {row.get("name")}.')
                menu.add_command(label='Same check as a pin on the map (then click the pin)', command=link)
            menu.tk_popup(event.x_root, event.y_root)
            return
        menu.add_command(label='Show on the map again', command=lambda: [
            self.pins.set(area, row.get('name'), hidden=None) for area in dict.fromkeys(hidden)
        ] and (self.save_pins(), self.reload()))
        menu.tk_popup(event.x_root, event.y_root)

    def on_side_press(self, event):
        self.side_drag = self.side.identify_row(event.y) if self.editing.get() else None

    def on_side_release(self, event):
        """Pin editor: a listed check dropped on the map gets its place there."""
        ident, self.side_drag = self.side_drag, None
        if not ident or not self.current:
            return
        try:
            target = self.side.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            target = None
        if target is not self.canvas:
            return
        row = next((r for r in self.rows if r['id'] == ident), None)
        if row is not None:
            self.place(row, event.x_root - self.canvas.winfo_rootx(), event.y_root - self.canvas.winfo_rooty())

    def map_area(self):
        """The area of the map shown (KokiriForest for KokiriForest_Child…), from its checks."""
        for row in self.rows:
            for place in row.get('places') or ():
                if place.get('map') == self.current and place.get('area'):
                    return place['area']
        return self.current.split('_')[0]

    def place(self, row, sx, sy):
        """Give a check with no place in the game a place on the map shown, at screen (sx, sy)."""
        x, z, spot = self.snapped(sx, sy)           # onto a game spot (a Gold Skulltula) within reach
        floor = self.floor.get(self.current) if self.floor_list() else None
        self.pins.set(self.map_area(), row.get('name') or row['id'], maps=[self.current], x=x, z=z, floor=floor,
                      spot=spot)
        self.save_pins()
        self.reload()

    def save_pins(self):
        try:
            self.pins.save()
            self.app.status.set(f'Pin corrections saved to {self.pins.path.name}.')
        except OSError as error:
            self.app.error(error)
        if hasattr(self.app, 'spot_flags'):          # a Gold Skulltula named: its save flag ticks it
            self.app.spot_flags()

    def on_wheel(self, event):
        steps = theme.wheel_units(getattr(event, 'num', 0), getattr(event, 'delta', 0))
        if self.current and steps:
            self.view().zoom_at(event.x, event.y, 1.25 ** (-steps))
            self.draw()

    def zoom(self, factor):
        if self.current:
            view = self.view()
            view.zoom_at(view.width / 2, view.height / 2, factor)
            self.draw()

    def fit(self):
        if self.current:
            self.views.pop(self.current, None)
            self.draw()

    # ---- tracker actions -----------------------------------------------------------------
    def toggle(self, ident):
        tracker = self.app.tracker
        if tracker is None or self.app.busy:
            return
        try:
            state = tracker.check_state(ident)
            if state.get('observed'):
                self.app.status.set('This collection is confirmed by the save; its state updates automatically.')
                return
            tracker.set_completed(ident, not state.get('completed', False))
            self.app.render_tracker()
        except Exception as error:
            self.app.error(error)

    def toggle_side(self, event=None):
        selection = self.side.selection()
        if selection:
            self.toggle(selection[0])

    def item_menu(self, check, event):
        """Right-click on a check whose item can be seen (a shop shelf): pick the item, clear it,
        or tick the check."""
        menu = tk.Menu(self.canvas, tearoff=False)
        menu.add_command(label=mm.shown_name(check.name), state='disabled')
        picked = item_picker.item_of(self.notes.get(check.id))
        menu.add_command(label='Set item…', command=lambda: self.pick_item(check))
        if picked:
            menu.add_command(label=f'Clear item ({item_picker.LABELS[picked]})',
                             command=lambda: self.set_note(check.id, ''))
        done = self.states.get(check.id, {}).get('completed')
        menu.add_command(label='Mark as not done' if done else 'Mark as done', command=lambda: self.toggle(check.id))
        menu.tk_popup(event.x_root, event.y_root)

    def pick_item(self, check):
        """The item picker: the game's Collection, Equipment and Items screens (and the rest), the
        player's own game's icons. A click sets the check's item."""
        window = tk.Toplevel(self.canvas)
        window.title(f'Item at {mm.shown_name(check.name)}')
        window.transient(self.canvas.winfo_toplevel())
        notebook = ttk.Notebook(window)
        notebook.pack(fill='both', expand=True, padx=8, pady=8)
        scale = 0.68
        hint = 'Click an item: it is noted for this check.'
        name = tk.StringVar(value=hint)
        ttk.Label(window, textvariable=name).pack(anchor='w', padx=10, pady=(0, 8))
        current = item_picker.item_of(self.notes.get(check.id))
        photos = []
        missing = [False]
        images = self.images()
        menu = images.ui_image('MenuBgA_00')                      # the game's own pause-menu art
        frames = {n: images.ui_image(f'MenuBtnBase_{n:02d}') for n in item_picker.FRAMES}

        def choose(key):
            window.destroy()
            self.set_note(check.id, item_picker.PREFIX + key)

        for screen in item_picker.SCREENS:
            title, _, _, (width, height), slots = screen
            page = tk.Canvas(notebook, width=width * scale, height=height * scale, background='#3a2a1c',
                             highlightthickness=0)
            notebook.add(page, text=title)
            art = item_picker.page_art(screen, menu, frames) if menu is not None else None
            if art is not None:
                from PIL import Image, ImageTk
                art = ImageTk.PhotoImage(art.resize((round(width * scale), round(height * scale)), Image.LANCZOS))
                photos.append(art)
                page.create_image(0, 0, anchor='nw', image=art)
            else:
                missing[0] = True
            oval = None
            if title == 'Equipment':                         # the game shows Link there: the name here
                ox0, oy0, ox1, oy1 = (v * scale for v in item_picker.EQUIPMENT_OVAL)
                oval = page.create_text((ox0 + ox1) / 2, (oy0 + oy1) / 2, text='', fill='#f2e6c8',
                                        width=ox1 - ox0 - 40, justify='center',
                                        font=(self.app.fonts.small[0], 14, 'bold'))
            boxes = []
            for x0, y0, x1, y1, frame, key, label in slots:
                x0, y0, x1, y1 = x0 * scale, y0 * scale, x1 * scale, y1 * scale
                boxes.append(((x0, y0, x1, y1), key, label))
                if key == current:
                    page.create_rectangle(x0, y0, x1, y1, outline='#f2d48a', width=3)
                if art is None:
                    page.create_rectangle(x0, y0, x1, y1, fill='#4a3826', outline='#2a1d12', width=2)
                side = int(min(x1 - x0, y1 - y0) * 0.82)
                photo = self.picker_photo(key, max(side, 16))
                photos.append(photo)
                if photo is not None:
                    page.create_image((x0 + x1) / 2, (y0 + y1) / 2, image=photo)
                else:
                    missing[0] = True
                    page.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=label, fill='#f2e6c8', width=x1 - x0 - 6,
                                     font=self.app.fonts.small)

            def slot_at(event, boxes=boxes):           # the whole slot is the button, not only its icon
                return next((found for found in boxes if found[0][0] <= event.x <= found[0][2]
                             and found[0][1] <= event.y <= found[0][3]), None)

            def moved(event, page=page, oval=oval, slot_at=slot_at):
                found = slot_at(event)
                text = found[2] if found else ''
                name.set(text or hint)
                page.configure(cursor='hand2' if found else '')
                if oval is not None:
                    page.itemconfigure(oval, text=text)

            def clicked(event, slot_at=slot_at):
                found = slot_at(event)
                if found:
                    choose(found[1])
            page.bind('<Motion>', moved)
            page.bind('<Button-1>', clicked)
        if current:                                      # open on the page of the item already picked
            for index, screen in enumerate(item_picker.SCREENS):
                if any(slot[5] == current for slot in screen[4]):
                    notebook.select(index)
                    break
        if missing[0]:
            name.set('Some icons are still being read from your game: their names are shown meanwhile.')
        window._photos = photos                          # keep the pictures alive with the window
        window.bind('<Escape>', lambda event: window.destroy())
        window.grab_set()

    def ask_note(self, check):
        current = self.notes.get(check.id, '')
        if item_picker.item_of(current):              # a picked item: a text note replaces it
            current = ''
        item = simpledialog.askstring(mm.shown_name(check.name), 'Note:',
                                      initialvalue=current, parent=self.canvas)
        if item is not None:
            self.set_note(check.id, item)

    def set_note(self, ident, item):
        tracker = self.app.tracker
        if tracker is None:
            return
        try:
            tracker.set_note(ident, item)
            self.app.render_tracker()
        except Exception as error:
            self.app.error(error)


DIRECTIONS = (('Up', 0), ('Up right', 45), ('Right', 90), ('Down right', 135),
              ('Down', 180), ('Down left', 225), ('Left', 270), ('Up left', 315))


_GRAIN = {}                            # (paper id, map height) -> the grain the map was drawn on


def parchment(paper, map_height, scale, origin, size):
    """The canvas filled with the same grain as behind the map (map_images.on_paper), at the
    map's scale and aligned on its corner (``origin``: where the map image's pixel 0, 0 is), so
    the parchment goes on seamlessly past the map. None when zoomed in too far to need it."""
    key = (id(paper), map_height)
    if key not in _GRAIN:
        if len(_GRAIN) > 8:
            _GRAIN.clear()
        ratio = map_height / paper.height                # the paper as on_paper sized it
        sized = paper if abs(ratio - 1) <= 0.001 else paper.resize((round(paper.width * ratio), map_height))
        _GRAIN[key] = mi.grain(sized)
    tile = _GRAIN[key]
    if tile.width * scale > 4 * size[0] and tile.height * scale > 4 * size[1]:
        return None                                      # zoomed in: the map fills the view
    return mi.parchment(tile, size, origin, scale)


def glyph(kind, size, colour, filled=False):
    """A small, smooth button icon drawn at four times its size and scaled down: ``pencil`` (the
    note button) or ``pin`` (a push pin; ``filled`` once pinned). RGBA PIL image."""
    from PIL import Image, ImageColor, ImageDraw
    big = size * 4
    image = Image.new('RGBA', (big, big))
    draw = ImageDraw.Draw(image)
    rgb = ImageColor.getrgb(colour)
    s = big / 24                                       # drawn on a 24-unit grid

    def p(*points):
        return [(x * s, y * s) for x, y in points]
    if kind == 'pencil':
        draw.polygon(p((15.5, 3.5), (20.5, 8.5), (8.5, 20.5), (3.5, 15.5)), fill=rgb)          # body
        draw.polygon(p((3.5, 15.5), (8.5, 20.5), (2.5, 21.5)), fill=rgb)                       # tip
        draw.line(p((13.4, 5.6), (18.4, 10.6)), fill=(0, 0, 0, 0), width=round(1.6 * s))       # ferrule gap
        draw.line(p((4.6, 16.6), (7.4, 19.4)), fill=(0, 0, 0, 0), width=round(1.2 * s))        # sharpened edge
    else:
        width = round(1.8 * s)
        head = p((7, 3), (17, 3), (15, 4.5), (15, 11), (18.5, 14.5), (5.5, 14.5), (9, 11), (9, 4.5))
        draw.polygon(head, fill=rgb if filled else None, outline=rgb, width=width)
        draw.line(p((12, 14.5), (12, 21.5)), fill=rgb, width=width)                          # needle
    return image.resize((size, size), Image.LANCZOS)


def count_badge(radius):
    """The round badge behind a group's count: cream disc, dark rim and a soft shadow, drawn 4x
    larger and scaled down so its edge stays smooth (Tk's own circles are jagged). RGBA image
    centred on the disc."""
    from PIL import Image, ImageDraw, ImageFilter
    k = 4
    side = (radius + 3) * 2
    big = Image.new('RGBA', (side * k, side * k))
    c = side * k / 2
    shadow = Image.new('RGBA', big.size)
    ImageDraw.Draw(shadow).ellipse((c - radius * k + k, c - radius * k + 2 * k, c + radius * k + k,
                                    c + radius * k + 2 * k), fill=(20, 28, 24, 150))
    big.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(k)))
    draw = ImageDraw.Draw(big)
    draw.ellipse((c - radius * k, c - radius * k, c + radius * k, c + radius * k), fill='#1f2a24')
    rim = round(1.5 * k)
    draw.ellipse((c - radius * k + rim, c - radius * k + rim, c + radius * k - rim, c + radius * k - rim),
                 fill='#fff4d6')
    return big.resize((side, side), Image.LANCZOS)


def map_pin(size):
    """The push pin on a pinned check's corner: dark, filled, with a light edge to stand out on the
    map, leaning 45 degrees clockwise. RGBA PIL image, ``size`` square."""
    from PIL import Image, ImageFilter
    pin = glyph('pin', size * 2, '#1f2a24', filled=True)
    edge = pin.getchannel('A').filter(ImageFilter.MaxFilter(5))
    halo = Image.new('RGBA', pin.size, (255, 253, 248, 255))
    halo.putalpha(edge)
    halo.alpha_composite(pin)
    turned_pin = halo.rotate(-45, resample=Image.BICUBIC, expand=True)
    return fitted(turned_pin, size)


def fitted(image, size):
    """``image`` scaled to fit a ``size`` square, centred on a transparent square of that size."""
    from PIL import Image
    image = image.convert('RGBA')
    box = image.getbbox()                           # trim the empty border first: icons fill the space
    if box:
        image = image.crop(box)
    scale = size / max(image.width, image.height)
    image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
    out = Image.new('RGBA', (size, size))
    out.alpha_composite(image, ((size - image.width) // 2, (size - image.height) // 2))
    return out


def turned(image, angle):
    """``image`` turned ``angle`` degrees clockwise (None stays None)."""
    if image is None or not angle:
        return image
    from PIL import Image
    return image.rotate(-angle, resample=Image.BICUBIC)


UNSET = 'unset'          # the tile of an inspectable check (a shop shelf) whose item is not set yet


def draw_square(canvas, x, y, size, status, shapes=True):
    """A status square; with ``shapes`` (the accessibility icons), its own shape inside too, so it
    reads without colours."""
    half = size / 2
    colour = mm.COLOURS[status]
    canvas.create_rectangle(x - half, y - half, x + half, y + half, fill=colour, outline='#1f2a24', width=1)
    if not shapes:
        return
    shape, white, q = mm.SHAPES[status], '#ffffff', size / 4
    if shape == 'dot':
        canvas.create_oval(x - q / 1.4, y - q / 1.4, x + q / 1.4, y + q / 1.4, fill=white, outline='')
    elif shape == 'cross':
        canvas.create_line(x - q, y - q, x + q, y + q, fill=white, width=2)
        canvas.create_line(x - q, y + q, x + q, y - q, fill=white, width=2)
    elif shape == 'tick':
        canvas.create_line(x - q, y, x - q / 3, y + q * 0.8, x + q, y - q, fill=white, width=2)
    elif shape == 'eye':
        canvas.create_oval(x - q * 1.3, y - q * 0.7, x + q * 1.3, y + q * 0.7, outline=white, width=1.5)
        canvas.create_oval(x - q / 3, y - q / 3, x + q / 3, y + q / 3, fill=white, outline='')
    elif shape == 'half':
        canvas.create_polygon(x + half - 1, y - half + 1, x + half - 1, y + half - 1, x - half + 1, y + half - 1,
                              fill='#fbd3a8', outline='')      # light lower half: "some of them" (no stipple: macOS)
    elif shape == 'question':
        canvas.create_text(x, y, text='?', fill='#1f2a24', font=('TkDefaultFont', max(int(size * 0.6), 7), 'bold'))
