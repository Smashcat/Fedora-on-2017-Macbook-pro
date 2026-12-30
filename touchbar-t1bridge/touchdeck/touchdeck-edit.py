#!/usr/bin/env python3
"""TouchDeck layout editor. Make a Touch Bar layout for an app: pick the app by clicking its window, add buttons, sliders
and icons, and see the Touch Bar as you go. Changes are saved as you make them, and TouchDeck (if it is running)
shows them within a couple of seconds.

    python3 touchdeck-edit.py [--layouts DIR]
    python3 touchdeck-edit.py --screenshot out.png     (draw the window to a file and quit; for testing)

Needs python3-gobject with GTK 4. "Pick window" uses KDE Plasma's window picker; on other desktops type the
window class into the Match box instead.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
for _p in (HERE, os.path.join(HERE, "..", "t1mux")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gi                                          # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk   # noqa: E402

import touchdeck_core as core                      # noqa: E402
import touchdeck_icons                             # noqa: E402
import touchdeck_sources as tsrc                   # noqa: E402
import touchdeck_theme as themes                   # noqa: E402
from t1mux_client import TouchbarClient            # noqa: E402
from t1mux import COLORS, THEME_COLORS, draw, normalize_layout, normalize_theme, place   # noqa: E402
from t1proto import KEYCODES, Canvas               # noqa: E402

COLOR_NAMES = ["(none)"] + sorted(COLORS)
STYLES = ["auto", "white", "original"]
KINDS = ["Button", "Folder button", "Slider", "Label", "Key", "Bar", "App button"]
ACTIONS = ["Run a command", "Open a row of buttons", "Open a Touch Bar app"]


def app_dir():
    """Where the Touch Bar apps are: apps/ beside this file when installed, else ../t1mux/apps."""
    beside = os.path.join(HERE, "apps")
    return beside if os.path.isdir(beside) else os.path.normpath(os.path.join(HERE, "..", "t1mux", "apps"))


def app_command(path):
    """The command that runs a chosen program file, with the home folder written as ~."""
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        path = "~" + path[len(home):]
    if not re.fullmatch(r"[\w@%+=:,./~-]+", path):
        import shlex
        path = shlex.quote(path)
    return "python3 " + path if path.rstrip("'").endswith(".py") else path
NEW = {
    "Button": {"type": "button", "text": "NEW", "run": ["true"]},
    "Folder button": {"type": "button", "text": "FOLDER", "folder": [{"type": "label", "text": "EMPTY"}]},
    "Slider": {"type": "slider", "text": "VOL", "value": 50, "source": "volume"},
    "Label": {"type": "label", "text": "LABEL"},
    "Key": {"type": "key", "key": "esc"},
    "Bar": {"type": "bar", "text": "CPU {value}%", "value": 0, "source": "cpu"},
    "App button": {"type": "button", "text": "STOCKS", "app": app_command(os.path.join(app_dir(), "t1mux-stocks.py"))},
}
# What a bar, slider or label can show. Index 0 is a fixed value; the last three take a text box.
SRC_BUILTIN = list(tsrc.BUILTINS)
SRC_ITEMS = (["Fixed value (set by hand)"] + [tsrc.BUILTINS[n][0] for n in SRC_BUILTIN] +
             ["Output of a command", "Number in a file", "Pushed by a program"])
SRC_KINDS = ("command", "file", "push")
SRC_HINTS = {
    "command": "A command that prints one number, run about once a second. Example: cat /run/user/1000/kps",
    "file": "A file holding one number, read about once a second.",
    "push": "Any program can set it with:  touchdeck-set NAME 42",
}


def source_index(src):
    """Position in SRC_ITEMS for a widget's source."""
    if not src:
        return 0
    if isinstance(src, str):
        return 1 + SRC_BUILTIN.index(src)
    if "name" in src:
        return 1 + SRC_BUILTIN.index(src["name"])
    return 1 + len(SRC_BUILTIN) + SRC_KINDS.index(next(k for k in SRC_KINDS if k in src))


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "layout"


def command_text(run):
    if isinstance(run, list):
        import shlex
        return " ".join(shlex.quote(a) for a in run)
    return run or ""


def dropdown(items, on_change):
    d = Gtk.DropDown.new_from_strings(items)
    d.connect("notify::selected", lambda *_: on_change())
    return d


class Editor(Gtk.ApplicationWindow):
    def __init__(self, app, directory):
        super().__init__(application=app, title="TouchDeck layouts", default_width=1180, default_height=720)
        self.dir = directory
        os.makedirs(self.dir, exist_ok=True)
        self.layouts = {}                 # file name -> layout dict
        self.curfile = None                  # file name of the layout being edited
        self.trail = []                   # folder buttons opened, outermost first
        self.index = None                 # selected widget in the current row
        self.loading = False
        self.save_timer = None
        self.dirty = False                # edits not yet written to disk
        self.sources = tsrc.Sources(sync=True)
        try:
            self.theme = themes.load(themes.theme_path(self.dir))
        except (OSError, ValueError):
            self.theme = dict(themes.DEFAULT)
        self.theme_timer = None
        self.client, self.held, self.watch = None, False, None     # our hold on the real Touch Bar
        self.backed_out = False      # BACK was tapped: stay off the bar until something is chosen or changed here
        self.connect("close-request", lambda *_: (self.flush_save(), self.theme_timer and (GLib.source_remove(self.theme_timer), self.save_theme()),
                                                   self.release_bar()) and False)
        GLib.timeout_add_seconds(1, self.tick)
        self.build_ui()
        self.load_all()

    # ---------------------------------------------------------------- UI
    def build_ui(self):
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.set_child(root)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        left.set_size_request(230, -1)
        root.append(left)
        left.append(Gtk.Label(label="App layouts", xalign=0, css_classes=["heading"]))
        self.layout_list = Gtk.ListBox()
        self.layout_list.connect("row-selected", self.on_layout_selected)
        sw = Gtk.ScrolledWindow(vexpand=True, child=self.layout_list)
        left.append(sw)
        new = Gtk.Button(label="New app layout…")
        new.connect("clicked", lambda *_: self.new_layout())
        left.append(new)
        look = Gtk.Button(label="Theme: font, corners, colours…")
        look.connect("clicked", lambda *_: self.open_theme())
        left.append(look)
        delete = Gtk.Button(label="Delete layout")
        delete.connect("clicked", lambda *_: self.delete_layout())
        left.append(delete)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)
        root.append(right)

        self.preview = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN, hexpand=True)
        self.preview.set_size_request(-1, 70)
        frame = Gtk.Frame(child=self.preview)
        right.append(Gtk.Label(label="Touch Bar preview", xalign=0, css_classes=["dim-label"]))
        right.append(frame)

        meta = Gtk.Grid(column_spacing=8, row_spacing=6)
        right.append(meta)
        self.name_entry = Gtk.Entry(hexpand=True)
        self.match_entry = Gtk.Entry(hexpand=True, placeholder_text="window classes, comma separated; desktop = no app focused")
        self.title_entry = Gtk.Entry(hexpand=True, placeholder_text="optional: only when the window title contains…")
        for e in (self.name_entry, self.match_entry, self.title_entry):
            e.connect("changed", lambda *_: self.on_meta())
        pick = Gtk.Button(label="Pick window…")
        pick.set_tooltip_text("Click on the window of the app this layout is for")
        pick.connect("clicked", lambda *_: self.pick_window(self.on_picked_for_match))
        for row, (label, widget) in enumerate((("Name", self.name_entry), ("App", self.match_entry), ("Title", self.title_entry))):
            meta.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
            meta.attach(widget, 1, row, 1, 1)
        meta.attach(pick, 2, 1, 1, 1)

        crumbs = Gtk.Box(spacing=8)
        self.crumb = Gtk.Label(xalign=0, hexpand=True)
        self.up_button = Gtk.Button(label="◀ Back to the row above")
        self.up_button.connect("clicked", lambda *_: self.leave_folder())
        crumbs.append(self.crumb)
        crumbs.append(self.up_button)
        right.append(crumbs)

        body = Gtk.Box(spacing=12, vexpand=True)
        right.append(body)

        listbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        listbox.set_size_request(320, -1)
        body.append(listbox)
        self.widget_list = Gtk.ListBox(activate_on_single_click=False)    # a single click only selects; double-click opens a folder
        self.widget_list.connect("row-selected", self.on_widget_selected)
        self.widget_list.connect("row-activated", lambda _lb, row: (setattr(self, "index", row.i), self.enter_folder()))
        listbox.append(Gtk.ScrolledWindow(vexpand=True, child=self.widget_list))
        add_row = Gtk.Box(spacing=6)
        self.kind = Gtk.DropDown.new_from_strings(KINDS)
        add = Gtk.Button(label="Add")
        add.connect("clicked", lambda *_: self.add_widget())
        add_row.append(self.kind)
        add_row.append(add)
        listbox.append(add_row)
        move = Gtk.Box(spacing=6)
        for label, fn in (("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1)), ("Remove", self.remove),
                          ("Open folder ▸", self.enter_folder)):
            b = Gtk.Button(label=label)
            b.connect("clicked", lambda _b, f=fn: f())
            move.append(b)
        listbox.append(move)

        self.propgrid = Gtk.Grid(column_spacing=8, row_spacing=6, hexpand=True, valign=Gtk.Align.START)
        body.append(self.propgrid)
        self.build_props()

        self.status = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
        right.append(self.status)

    def build_props(self):
        p = self.propgrid
        self.text_entry = Gtk.Entry(hexpand=True)
        self.text_entry.connect("changed", lambda *_: self.on_prop("text"))
        self.color_dd = dropdown(COLOR_NAMES, lambda: self.on_prop("color"))
        self.icon_entry = Gtk.Entry(hexpand=True, placeholder_text="theme icon name or image file")
        self.icon_entry.connect("changed", lambda *_: self.on_prop("icon"))
        self.icon_pick = Gtk.Button(label="Choose…")
        self.icon_pick.connect("clicked", lambda *_: self.choose_icon())
        self.style_dd = dropdown(STYLES, lambda: self.on_prop("icon_style"))
        self.width_spin = Gtk.SpinButton.new_with_range(0, 1500, 10)
        self.width_spin.connect("value-changed", lambda *_: self.on_prop("w"))
        self.action_dd = dropdown(ACTIONS, lambda: self.on_prop("action"))
        self.app_entry = Gtk.Entry(hexpand=True, placeholder_text="program or command, for example: python3 ~/t1mux/apps/t1mux-system.py")
        self.app_entry.connect("changed", lambda *_: self.on_prop("app"))
        self.app_pick = Gtk.Button(label="Choose…")
        self.app_pick.connect("clicked", lambda *_: self.choose_app())
        app_box = Gtk.Box(spacing=6)
        app_box.append(self.app_entry)
        app_box.append(self.app_pick)
        self.run_entry = Gtk.Entry(hexpand=True, placeholder_text="command, for example: konsole")
        self.run_entry.connect("changed", lambda *_: self.on_prop("run"))
        self.open_button = Gtk.Button(label="Edit the buttons inside ▸")
        self.open_button.connect("clicked", lambda *_: self.enter_folder())
        self.key_dd = dropdown(list(KEYCODES), lambda: self.on_prop("key"))
        self.value_spin = Gtk.SpinButton.new_with_range(0, 100, 5)
        self.value_spin.connect("value-changed", lambda *_: self.on_prop("value"))
        self.hint = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
        self.src_dd = dropdown(SRC_ITEMS, lambda: self.on_prop("source"))
        self.src_arg = Gtk.Entry(hexpand=True)
        self.src_arg.connect("changed", lambda *_: self.on_prop("source"))
        self.src_min = Gtk.Entry(hexpand=True, placeholder_text="default")
        self.src_min.connect("changed", lambda *_: self.on_prop("source"))
        self.src_max = Gtk.Entry(hexpand=True, placeholder_text="default")
        self.src_max.connect("changed", lambda *_: self.on_prop("source"))
        self.src_hint = Gtk.Label(xalign=0, wrap=True, max_width_chars=48, css_classes=["dim-label"])
        icon_box = Gtk.Box(spacing=6)
        icon_box.append(self.icon_entry)
        icon_box.append(self.icon_pick)
        self.rows = {}
        for r, (key, label, widget) in enumerate((
                ("text", "Text", self.text_entry), ("color", "Colour", self.color_dd), ("icon", "Icon", icon_box),
                ("icon_style", "Icon colour", self.style_dd), ("w", "Width (0 = automatic)", self.width_spin),
                ("action", "When tapped", self.action_dd), ("run", "Command", self.run_entry), ("app", "App", app_box),
                ("open", "", self.open_button), ("key", "Key", self.key_dd), ("value", "Value", self.value_spin),
                ("source", "Shows", self.src_dd), ("src_arg", "", self.src_arg),
                ("src_min", "Empty at (raw)", self.src_min), ("src_max", "Full at (raw)", self.src_max),
                ("src_hint", "", self.src_hint), ("hint", "", self.hint))):
            lab = Gtk.Label(label=label, xalign=0)
            p.attach(lab, 0, r, 1, 1)
            p.attach(widget, 1, r, 1, 1)
            self.rows[key] = (lab, widget)

    # ---------------------------------------------------------------- layouts on disk
    def load_all(self):
        self.layouts = {}
        for fn in sorted(os.listdir(self.dir)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(self.dir, fn), encoding="utf-8") as f:
                        obj = json.load(f)
                    if isinstance(obj, dict):
                        self.layouts[fn] = obj
                except (OSError, ValueError):
                    pass
        self.refill_layouts(select=next(iter(self.layouts), None))

    def refill_layouts(self, select=None):
        self.loading = True
        while (row := self.layout_list.get_row_at_index(0)):
            self.layout_list.remove(row)
        target = None
        for fn, obj in self.layouts.items():
            row = Gtk.ListBoxRow()
            row.fn = fn
            row.set_child(Gtk.Label(label=obj.get("name") or fn[:-5], xalign=0, margin_top=4, margin_bottom=4, margin_start=6))
            self.layout_list.append(row)
            if fn == select:
                target = row
        self.loading = False
        if target:
            self.layout_list.select_row(target)
        else:
            self.curfile = None
            self.show_layout()

    def on_layout_selected(self, _lb, row):
        if self.loading:
            return
        self.backed_out = False
        self.flush_save()
        self.curfile = row.fn if row else None
        self.trail, self.index = [], None
        self.show_layout()

    def new_layout(self):
        self.flush_save()
        self.set_status("Click on the window of the app you want a layout for (Esc cancels)…")
        self.pick_window(self.on_picked_for_new)

    def on_picked_for_new(self, info):
        cls = (info or {}).get("resourceClass") or ""
        title = (info or {}).get("caption") or ""
        name = cls.split(".")[-1].capitalize() if cls else "New layout"
        obj = {"name": name, "match": [cls] if cls else [], "widgets": [{"type": "key", "key": "esc"}]}
        fn = self.unique_name(slug(name))
        self.layouts[fn] = obj
        self.write(fn)
        self.refill_layouts(select=fn)
        self.set_status("Layout for %s created. Add buttons on the right." % (cls or "a new app") if cls
                        else "Picking was cancelled; type the app's window class into the App box.")

    def delete_layout(self):
        if not self.curfile:
            return
        fn, label = self.curfile, self.layouts[self.curfile].get("name", self.curfile)
        dialog = Gtk.AlertDialog(message="Delete the layout “%s”?" % label, detail="Its file is removed from the disk.")
        dialog.set_buttons(["Cancel", "Delete"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(d, res):
            try:
                if d.choose_finish(res) != 1:
                    return
            except GLib.Error:
                return
            try:
                os.unlink(os.path.join(self.dir, fn))
            except OSError:
                pass
            self.layouts.pop(fn, None)
            self.curfile = None
            self.refill_layouts(select=next(iter(self.layouts), None))
        dialog.choose(self, None, done)

    def unique_name(self, base):
        fn, n = base + ".json", 2
        while fn in self.layouts or os.path.exists(os.path.join(self.dir, fn)):
            fn, n = "%s-%d.json" % (base, n), n + 1
        return fn

    # ---------------------------------------------------------------- saving
    def schedule_save(self):
        self.dirty = True
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.save_timer = GLib.timeout_add(500, self.flush_save)

    def flush_save(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
            self.save_timer = None
        if self.dirty and self.curfile and self.curfile in self.layouts:
            self.write(self.curfile)
        self.dirty = False
        return False

    def write(self, fn):
        obj = self.layouts[fn]
        try:
            if not obj.get("match"):
                raise ValueError("choose which app this is for (App box) before it can be saved")
            core.check_widgets(obj.get("widgets"))
        except ValueError as e:
            self.set_status("Not saved yet: %s" % e, error=True)
            return
        path = os.path.join(self.dir, fn)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
        self.set_status("Saved.")

    def set_status(self, text, error=False):
        self.status.set_text(text)
        (self.status.add_css_class if error else self.status.remove_css_class)("error")

    # ---------------------------------------------------------------- current layout and row
    @property
    def obj(self):
        return self.layouts.get(self.curfile)

    def row_widgets(self):
        row = self.obj["widgets"]
        for w in self.trail:
            row = w["folder"]
        return row

    def show_layout(self):
        self.loading = True
        o = self.obj
        for e in (self.name_entry, self.match_entry, self.title_entry):
            e.set_sensitive(bool(o))
        self.name_entry.set_text(o.get("name", "") if o else "")
        self.match_entry.set_text(", ".join(o.get("match", [])) if o else "")
        self.title_entry.set_text(o.get("title_contains", "") if o else "")
        self.loading = False
        self.refill_widgets()

    def refill_widgets(self, select=None):
        self.loading = True
        while (row := self.widget_list.get_row_at_index(0)):
            self.widget_list.remove(row)
        o = self.obj
        self.up_button.set_visible(bool(self.trail))
        self.crumb.set_text(" ▸ ".join([o.get("name", "")] + [w.get("text") or "folder" for w in self.trail]) if o else "Make a new layout, or choose one on the left.")
        target = None
        if o:
            for i, w in enumerate(self.row_widgets()):
                row = Gtk.ListBoxRow()
                row.i = i
                kind = w.get("type")
                label = "%s   %s" % (kind.upper() if kind != "key" else "KEY " + w.get("key", "").upper(), w.get("text", ""))
                if w.get("icon"):
                    label += "   [%s]" % os.path.basename(w["icon"])
                if "folder" in w:
                    label += "   ▸"
                if "app" in w:
                    label += "   (app)"
                row.set_child(Gtk.Label(label=label, xalign=0, margin_top=3, margin_bottom=3, margin_start=6))
                self.widget_list.append(row)
                if i == select:
                    target = row
        self.loading = False
        self.index = select if target else None
        if target:
            self.widget_list.select_row(target)
        self.show_props()
        self.refresh_preview()

    def on_widget_selected(self, _lb, row):
        if self.loading:
            return
        self.backed_out = False
        self.index = row.i if row else None
        self.show_props()

    def current(self):
        if self.obj is None or self.index is None:
            return None
        row = self.row_widgets()
        return row[self.index] if self.index < len(row) else None

    # ---------------------------------------------------------------- editing widgets
    def add_widget(self):
        if not self.obj:
            return
        import copy
        kind = KINDS[self.kind.get_selected()]
        row = self.row_widgets()
        row.append(copy.deepcopy(NEW[kind]))
        self.changed(select=len(row) - 1)
        if "folder" in row[-1]:
            self.enter_folder()               # the next thing to do is fill it in

    def remove(self):
        if self.current() is not None:
            row = self.row_widgets()
            del row[self.index]
            self.changed(select=min(self.index, len(row) - 1) if row else None)

    def move(self, d):
        row = self.row_widgets()
        i, j = self.index, (self.index or 0) + d
        if self.current() is not None and 0 <= j < len(row):
            row[i], row[j] = row[j], row[i]
            self.changed(select=j)

    def enter_folder(self):
        w = self.current()
        if w is not None and "folder" in w:
            self.trail.append(w)
            self.index = None
            self.refill_widgets()

    def leave_folder(self):
        if self.trail:
            self.trail.pop()
            self.index = None
            self.refill_widgets()

    def changed(self, select=None):
        self.backed_out = False
        self.refill_widgets(select=select)
        self.schedule_save()

    def on_meta(self):
        if self.loading or not self.obj:
            return
        o = self.obj
        o["name"] = self.name_entry.get_text()
        o["match"] = [m.strip() for m in self.match_entry.get_text().split(",") if m.strip()]
        title = self.title_entry.get_text().strip()
        if title:
            o["title_contains"] = title
        else:
            o.pop("title_contains", None)
        row = self.layout_list.get_selected_row()
        if row:
            row.get_child().set_text(o["name"] or self.curfile[:-5])
        self.schedule_save()

    def show_props(self):
        w = self.current()
        self.loading = True
        visible = set()
        if w is not None:
            kind = w["type"]
            visible = {"text", "color", "w"}
            if kind in ("button", "key", "label"):
                visible |= {"icon", "icon_style"}
            if kind == "key":
                visible = {"text", "color", "w", "icon", "icon_style", "key"}
            if kind == "button":
                visible |= {"action"} | ({"open", "hint"} if "folder" in w else {"app", "hint"} if "app" in w else {"run"})
                if "app" in w:
                    self.hint.set_text("A program that draws on the Touch Bar. It takes the whole bar, BACK returns to "
                                       "your buttons, and it is closed when you switch to another window.")
                if "folder" in w:
                    self.hint.set_text("Tapping this swaps the Touch Bar to a row of its own buttons, with a < button to come back. "
                                       "Click the button above (or double-click it in the list) to edit that row; "
                                       "use ◀ Back at the top to return to this one.")
            if kind == "slider":
                visible |= {"run", "value", "hint"}
                self.hint.set_text("Command (optional when Shows is volume, brightness, mic, keyboard backlight or track position, "
                                   "which the slider sets itself): {value} becomes the slider position, 0 to 100.")
            if kind == "bar":
                visible |= {"value"}
            if kind in ("bar", "slider", "label"):
                sel = source_index(w.get("source"))
                visible |= {"source", "src_hint"}
                if sel > len(SRC_BUILTIN):
                    visible |= {"src_arg"}
                if sel:
                    visible |= {"src_min", "src_max"}
                if sel:
                    visible.discard("value")                  # the source decides it
                    self.src_hint.set_text(self.source_hint(w["source"], sel) + "  Use {value} (0-100) or {raw} in the text.")
                else:
                    self.src_hint.set_text("")
            self.text_entry.set_text(w.get("text", ""))
            self.color_dd.set_selected(COLOR_NAMES.index(w["color"]) if w.get("color") in COLORS else 0)
            self.icon_entry.set_text(w.get("icon", ""))
            self.style_dd.set_selected(STYLES.index(w["icon_style"]) if w.get("icon_style") in STYLES else 0)
            self.width_spin.set_value(w.get("w") or 0)
            self.action_dd.set_selected(1 if "folder" in w else 2 if "app" in w else 0)
            self.run_entry.set_text(command_text(w.get("run")))
            self.app_entry.set_text(command_text(w.get("app")))
            self.key_dd.set_selected(list(KEYCODES).index(w.get("key", "esc")))
            self.value_spin.set_value(w.get("value", 0))
            src = w.get("source")
            sd = src if isinstance(src, dict) else {}
            self.src_dd.set_selected(source_index(src))
            self.src_arg.set_text(next((sd[k] for k in SRC_KINDS if k in sd), ""))
            self.src_min.set_text("" if "min" not in sd else str(sd["min"]))
            self.src_max.set_text("" if "max" not in sd else str(sd["max"]))
        for key, (lab, widget) in self.rows.items():
            lab.set_visible(key in visible)
            widget.set_visible(key in visible)
        self.loading = False

    def on_prop(self, key):
        w = self.current()
        if self.loading or w is None:
            return
        self.backed_out = False
        if key == "text":
            w["text"] = self.text_entry.get_text()
        elif key == "color":
            i = self.color_dd.get_selected()
            if i:
                w["color"] = COLOR_NAMES[i]
            else:
                w.pop("color", None)
        elif key == "icon":
            icon = self.icon_entry.get_text().strip()
            if icon:
                w["icon"] = icon
            else:
                w.pop("icon", None)
        elif key == "icon_style":
            style = STYLES[self.style_dd.get_selected()]
            if style == "auto":
                w.pop("icon_style", None)
            else:
                w["icon_style"] = style
        elif key == "w":
            v = int(self.width_spin.get_value())
            if v >= 40:
                w["w"] = v
            else:
                w.pop("w", None)
        elif key == "run":
            run = self.run_entry.get_text().strip()
            if run:
                w["run"] = run
            else:
                w.pop("run", None)
        elif key == "app":
            w["app"] = self.app_entry.get_text().strip()      # left empty, the layout is not saved and says why
        elif key == "action":
            choice = self.action_dd.get_selected()
            opened = choice == 1 and "folder" not in w
            if opened:
                w.pop("run", None)
                w.pop("app", None)
                w["folder"] = [{"type": "label", "text": "EMPTY"}]
            elif choice == 2 and "app" not in w:
                command = w.pop("run", None)
                w.pop("folder", None)
                w["app"] = command if command not in (None, "true", ["true"]) else NEW["App button"]["app"]
            elif choice == 0:
                w.pop("folder", None)
                if "app" in w:
                    w["run"] = w.pop("app")
            self.changed(select=self.index)
            if opened:
                self.enter_folder()
            return
        elif key == "key":
            w["key"] = list(KEYCODES)[self.key_dd.get_selected()]
        elif key == "value":
            w["value"] = int(self.value_spin.get_value())
        elif key == "source":
            before = source_index(w.get("source"))
            self.set_source(w)
            if source_index(w.get("source")) != before:     # the choice changed, so other boxes appear or go
                self.changed(select=self.index)
                return
        self.refresh_row_label()
        self.refresh_preview()
        self.schedule_save()

    def source_hint(self, src, sel):
        if sel <= len(SRC_BUILTIN):
            name = SRC_BUILTIN[sel - 1]
            extra = "  A slider here sets it directly." if name in tsrc.SETTABLE else ""
            return "Live from this computer." + extra
        return SRC_HINTS[SRC_KINDS[sel - 1 - len(SRC_BUILTIN)]] + "  Empty/Full set which raw numbers fill the bar (default 0 to 100). The preview shows the middle value."

    def set_source(self, w):
        """Turn the Shows / text / range boxes into the widget's "source"."""
        sel = self.src_dd.get_selected()
        if sel == 0:
            w.pop("source", None)
            return
        if sel <= len(SRC_BUILTIN):
            src = {"name": SRC_BUILTIN[sel - 1]}
        else:
            src = {SRC_KINDS[sel - 1 - len(SRC_BUILTIN)]: self.src_arg.get_text().strip()}
        for key, entry in (("min", self.src_min), ("max", self.src_max)):
            try:
                src[key] = float(entry.get_text()) if entry.get_text().strip() else None
            except ValueError:
                src[key] = None
            if src[key] is None:
                del src[key]
            elif src[key] == int(src[key]):
                src[key] = int(src[key])
        w["source"] = src["name"] if list(src) == ["name"] else src

    def refresh_row_label(self):
        row = self.widget_list.get_selected_row()
        w = self.current()
        if row and w is not None:
            kind = w["type"]
            label = "%s   %s" % (kind.upper() if kind != "key" else "KEY " + w.get("key", "").upper(), w.get("text", ""))
            if w.get("icon"):
                label += "   [%s]" % os.path.basename(w["icon"])
            if "folder" in w:
                label += "   ▸"
            row.get_child().set_text(label)

    # ---------------------------------------------------------------- preview
    def refresh_preview(self):
        if not self.obj:
            self.preview.set_paintable(None)
            self.release_bar()
            return
        try:
            widgets, _ = core.build(self.obj["widgets"], [w["folder"] for w in self.trail], touchdeck_icons.resolve,
                                    lambda s: self.sources.read(s, preview=True),
                                    lambda text: themes.text_image(self.theme, text))
            layout = normalize_layout(widgets)
        except (ValueError, KeyError, TypeError) as e:
            self.set_status("Cannot draw this yet: %s" % e, error=True)
            return
        look = themes.protocol(self.theme)
        self.show_on_bar(widgets, look)
        canvas = Canvas(2170, 60)
        draw(canvas, layout, set(), normalize_theme(look))
        right = max([x + w for _i, (x, _y, w, _h) in place(layout, 60)] + [600]) + 24
        px = canvas.px
        rgb = bytearray(right * 60 * 3)
        for y in range(60):
            src = px[y * 2170 * 4:(y * 2170 + right) * 4]
            dst = y * right * 3
            rgb[dst:dst + right * 3:3] = src[2::4]
            rgb[dst + 1:dst + right * 3:3] = src[1::4]
            rgb[dst + 2:dst + right * 3:3] = src[0::4]
        pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(rgb)), GdkPixbuf.Colorspace.RGB, False, 8, right, 60, right * 3)
        self.preview.set_paintable(Gdk.Texture.new_for_pixbuf(pb))

    # ---------------------------------------------------------------- theme
    def open_theme(self):
        """The look shared by all layouts. Everything here saves as it changes and shows on the Touch Bar at once."""
        win = Gtk.Window(title="TouchDeck theme", transient_for=self, default_width=480, default_height=640)
        grid = Gtk.Grid(column_spacing=10, row_spacing=8, margin_top=14, margin_bottom=14, margin_start=14, margin_end=14)
        win.set_child(Gtk.ScrolledWindow(child=grid))
        families = ["Pixel (built-in)"] + themes.fonts()
        t = self.theme
        busy = {"loading": True}
        font = Gtk.DropDown.new_from_strings(families)
        font.set_enable_search(True)
        font.set_selected(families.index(t["font"]) if t["font"] in families else 0)
        size = Gtk.SpinButton.new_with_range(10, 40, 1)
        size.set_value(t["font_size"])
        bold = Gtk.CheckButton(label="Bold", active=t["bold"])
        upper = Gtk.CheckButton(label="Capital letters", active=t["uppercase"])
        radius = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 30, 1)
        radius.set_value(t["radius"])
        radius.set_hexpand(True)
        radius.set_draw_value(True)
        note = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"], max_width_chars=44)
        if not themes.fonts():
            note.set_text("System fonts need python3-gobject with Pango and pycairo; only the pixel font is available.")
        else:
            note.set_text("Fonts other than Pixel are drawn as images, so sliders show their text without the number.")
        rows = [("Font", font), ("Size (px)", size), ("", bold), ("", upper), ("Rounded corners", radius), ("", note)]
        for r, (label, w) in enumerate(rows):
            grid.attach(Gtk.Label(label=label, xalign=0), 0, r, 1, 1)
            grid.attach(w, 1, r, 2, 1)
        r = len(rows)
        grid.attach(Gtk.Label(label="Default colours (for widgets with no colour of their own)", xalign=0, css_classes=["heading"], margin_top=10), 0, r, 3, 1)
        pickers = {}

        def hexof(rgba):
            return "#%02x%02x%02x" % tuple(round(max(0, min(1, v)) * 255) for v in (rgba.red, rgba.green, rgba.blue))

        def rgba_of(rgb):
            c = Gdk.RGBA()
            c.red, c.green, c.blue, c.alpha = rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, 1
            return c

        names = {"button": "Button", "border": "Outline", "bar_fill": "Bar and slider fill", "bar_track": "Bar and slider empty part",
                 "text": "Text", "label_text": "Label text", "pressed": "Pressed button", "pressed_text": "Pressed text",
                 "background": "Background", "back": "BACK button", "back_text": "BACK button text"}
        current = normalize_theme({"colors": t["colors"], "palette": t["palette"]})
        for key, label in names.items():
            r += 1
            b = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), rgba=rgba_of(current["colors"][key]))
            b.connect("notify::rgba", lambda *_: changed())
            grid.attach(Gtk.Label(label=label, xalign=0), 0, r, 1, 1)
            grid.attach(b, 1, r, 1, 1)
            pickers[("colors", key)] = b
        r += 1
        grid.attach(Gtk.Label(label="Named colours (what “blue”, “red” and so on look like)", xalign=0, css_classes=["heading"], margin_top=10), 0, r, 3, 1)
        for key in sorted(COLORS):
            r += 1
            b = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), rgba=rgba_of(current["palette"].get(key, COLORS[key])))
            b.connect("notify::rgba", lambda *_: changed())
            grid.attach(Gtk.Label(label=key.capitalize(), xalign=0), 0, r, 1, 1)
            grid.attach(b, 1, r, 1, 1)
            pickers[("palette", key)] = b
        r += 1
        reset = Gtk.Button(label="Reset to the default theme", margin_top=10)
        grid.attach(reset, 0, r, 3, 1)

        def changed():
            if busy["loading"]:
                return
            theme = {"font": families[font.get_selected()] if font.get_selected() else themes.PIXEL,
                     "font_size": int(size.get_value()), "bold": bold.get_active(), "uppercase": upper.get_active(),
                     "radius": int(radius.get_value()), "colors": {}, "palette": {}}
            for (group, key), b in pickers.items():
                value = hexof(b.get_rgba())
                default = THEME_COLORS[key] if group == "colors" else COLORS[key]
                if value != "#%02x%02x%02x" % tuple(default):          # only what differs from the built-in look is stored
                    theme[group][key] = value
            self.set_theme(theme)

        def do_reset(*_):
            busy["loading"] = True
            font.set_selected(0)
            size.set_value(themes.DEFAULT["font_size"])
            bold.set_active(False)
            upper.set_active(True)
            radius.set_value(0)
            for (group, key), b in pickers.items():
                b.set_rgba(rgba_of(THEME_COLORS[key] if group == "colors" else COLORS[key]))
            busy["loading"] = False
            changed()

        font.connect("notify::selected", lambda *_: changed())
        for w in (size, radius):
            w.connect("value-changed", lambda *_: changed())
        for w in (bold, upper):
            w.connect("toggled", lambda *_: changed())
        reset.connect("clicked", do_reset)
        busy["loading"] = False
        win.present()

    def set_theme(self, theme):
        """Use and save a new theme (the file write waits a moment so dragging a slider is not slow)."""
        self.backed_out = False
        try:
            self.theme = themes.check(theme)
        except ValueError as e:
            self.set_status("Theme not applied: %s" % e, error=True)
            return
        self.refresh_preview()
        if self.theme_timer:
            GLib.source_remove(self.theme_timer)
        self.theme_timer = GLib.timeout_add(500, self.save_theme)

    def save_theme(self):
        self.theme_timer = None
        themes.save(themes.theme_path(self.dir), self.theme)
        self.set_status("Theme saved.")
        return False

    # ---------------------------------------------------------------- the real Touch Bar
    def tick(self):
        """Once a second: keep the live numbers moving in the preview and on the Touch Bar."""
        if self.obj and core.is_live(self.obj["widgets"], [w["folder"] for w in self.trail]):
            self.refresh_preview()
        return True

    def show_on_bar(self, widgets, look=None):
        """Show the layout being edited on the Touch Bar itself, if t1mux is running. Taps on it do nothing here."""
        if self.backed_out:
            return                            # otherwise the once-a-second redraw would take the bar straight back
        try:
            if self.client is None:
                self.client = TouchbarClient()
                self.held = False
                self.watch = GLib.io_add_watch(self.client.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.on_bar_event)
            if self.held:
                self.client.update(widgets, look)
            else:
                self.client.acquire("TouchDeck editor", widgets, look)
                self.held = True
        except OSError:
            self.drop_bar()

    def on_bar_event(self, _fd, _cond):
        while self.client:
            try:
                ev = self.client.next_event(timeout=0)
            except (EOFError, OSError):
                self.watch = None                  # returning False removes the watch
                self.drop_bar()
                return False
            if ev is None:
                return True
            if ev.get("event") == "dismissed":     # BACK was tapped on the Touch Bar
                self.held, self.backed_out = False, True
            elif ev.get("event") == "resumed":
                self.refresh_preview()
        return False

    def release_bar(self):
        if self.client and self.held:
            try:
                self.client.release()
            except OSError:
                pass
        self.held = False

    def drop_bar(self):
        if self.watch is not None:
            GLib.source_remove(self.watch)
            self.watch = None
        if self.client:
            try:
                self.client.close()
            except OSError:
                pass
        self.client, self.held = None, False

    # ---------------------------------------------------------------- window picker and icon chooser
    def pick_window(self, callback):
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as e:
            self.set_status("No session bus: %s" % e.message, error=True)
            return
        self.set_status("Click on the window of the app (Esc cancels)…")

        def done(conn, res):
            try:
                info = conn.call_finish(res).unpack()[0]
            except GLib.Error as e:
                self.set_status("Window picking was cancelled or is not available here (%s)." % e.message.split(":")[-1].strip(), error=True)
                callback(None)
                return
            callback({k: (v if not isinstance(v, GLib.Variant) else v.unpack()) for k, v in info.items()})
        bus.call("org.kde.KWin", "/KWin", "org.kde.KWin", "queryWindowInfo", None, GLib.VariantType("(a{sv})"),
                 Gio.DBusCallFlags.NONE, 120000, None, done)

    def on_picked_for_match(self, info):
        if not info or not self.obj:
            return
        cls = info.get("resourceClass") or info.get("resourceName") or ""
        if not cls:
            self.set_status("That window did not report a class.", error=True)
            return
        self.match_entry.set_text(cls)
        self.set_status("This layout is now for %s (%s)." % (cls, info.get("caption", "")))
        self.present()

    def choose_app(self):
        if self.current() is None:
            return

        def done(dialog, result):
            try:
                chosen = dialog.open_finish(result)
            except GLib.Error:
                return                                        # cancelled
            self.app_entry.set_text(app_command(chosen.get_path()))
        dialog = Gtk.FileDialog(title="Choose a Touch Bar app", initial_folder=Gio.File.new_for_path(app_dir()))
        dialog.open(self, None, done)

    def choose_icon(self):
        if self.current() is None:
            return
        win = Gtk.Window(title="Choose an icon", transient_for=self, modal=True, default_width=560, default_height=520)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, margin_bottom=10, margin_start=10, margin_end=10)
        win.set_child(box)
        search = Gtk.SearchEntry(placeholder_text="search theme icons, for example: volume")
        box.append(search)
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=8, homogeneous=True, valign=Gtk.Align.START)
        box.append(Gtk.ScrolledWindow(vexpand=True, child=flow))
        bottom = Gtk.Box(spacing=8)
        file_btn = Gtk.Button(label="Use an image file…")
        none_btn = Gtk.Button(label="No icon")
        bottom.append(file_btn)
        bottom.append(none_btn)
        box.append(bottom)

        def choose(value):
            self.icon_entry.set_text(value)
            win.close()

        def fill(*_):
            while (c := flow.get_first_child()):
                flow.remove(c)
            term = search.get_text().strip().lower()
            if len(term) < 2:
                return
            for name in [n for n in touchdeck_icons.names() if term in n][:96]:
                png = touchdeck_icons.resolve(name, "original")
                if not png:
                    continue
                b = Gtk.Button(tooltip_text=name)
                b.set_child(Gtk.Image.new_from_file(png))
                b.connect("clicked", lambda _b, n=name: choose(n))
                flow.append(b)
        search.connect("search-changed", fill)

        def file_done(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return
            choose(f.get_path())
        file_btn.connect("clicked", lambda *_: Gtk.FileDialog(title="Choose an image").open(win, None, file_done))
        none_btn.connect("clicked", lambda *_: choose(""))
        win.present()


class App(Gtk.Application):
    def __init__(self, directory, screenshot=None):
        super().__init__(application_id="org.touchdeck.Editor", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.directory, self.screenshot = directory, screenshot

    def do_activate(self):
        win = Editor(self, self.directory)
        win.present()
        if self.screenshot:
            if os.environ.get("TOUCHDECK_SHOT_WIDGET"):
                win.widget_list.select_row(win.widget_list.get_row_at_index(int(os.environ["TOUCHDECK_SHOT_WIDGET"])))
            GLib.timeout_add(1200, self.take, win)

    def take(self, win):
        paintable = Gtk.WidgetPaintable.new(win)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, win.get_width(), win.get_height())
        node = snap.to_node()
        tex = win.get_native().get_renderer().render_texture(node, None)
        tex.save_to_png(self.screenshot)
        self.quit()
        return False


def main():
    args = sys.argv[1:]
    directory = core.config_dir()
    shot = None
    while args:
        a = args.pop(0)
        if a == "--layouts" and args:
            directory = args.pop(0)
        elif a == "--screenshot" and args:
            shot = args.pop(0)
        else:
            sys.exit(__doc__)
    sys.exit(App(directory, shot).run([sys.argv[0]]))


if __name__ == "__main__":
    main()
