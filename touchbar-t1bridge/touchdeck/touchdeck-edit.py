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
from t1mux import COLORS, draw, normalize_layout, place   # noqa: E402
from t1proto import KEYCODES, Canvas               # noqa: E402

COLOR_NAMES = ["(none)"] + sorted(COLORS)
STYLES = ["auto", "white", "original"]
KINDS = ["Button", "Folder button", "Slider", "Label", "Key", "Bar"]
NEW = {
    "Button": {"type": "button", "text": "NEW", "run": ["true"]},
    "Folder button": {"type": "button", "text": "FOLDER", "folder": [{"type": "label", "text": "EMPTY"}]},
    "Slider": {"type": "slider", "text": "LEVEL", "value": 50, "run": ["true"]},
    "Label": {"type": "label", "text": "LABEL"},
    "Key": {"type": "key", "key": "esc"},
    "Bar": {"type": "bar", "text": "BAR", "value": 50},
}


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
        self.widget_list = Gtk.ListBox()
        self.widget_list.connect("row-selected", self.on_widget_selected)
        listbox.append(Gtk.ScrolledWindow(vexpand=True, child=self.widget_list))
        add_row = Gtk.Box(spacing=6)
        self.kind = Gtk.DropDown.new_from_strings(KINDS)
        add = Gtk.Button(label="Add")
        add.connect("clicked", lambda *_: self.add_widget())
        add_row.append(self.kind)
        add_row.append(add)
        listbox.append(add_row)
        move = Gtk.Box(spacing=6)
        for label, fn in (("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1)), ("Remove", self.remove)):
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
        self.action_dd = dropdown(["Run a command", "Open a row of buttons"], lambda: self.on_prop("action"))
        self.run_entry = Gtk.Entry(hexpand=True, placeholder_text="command, for example: konsole")
        self.run_entry.connect("changed", lambda *_: self.on_prop("run"))
        self.open_button = Gtk.Button(label="Edit that row ▸")
        self.open_button.connect("clicked", lambda *_: self.enter_folder())
        self.key_dd = dropdown(list(KEYCODES), lambda: self.on_prop("key"))
        self.value_spin = Gtk.SpinButton.new_with_range(0, 100, 5)
        self.value_spin.connect("value-changed", lambda *_: self.on_prop("value"))
        self.hint = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
        icon_box = Gtk.Box(spacing=6)
        icon_box.append(self.icon_entry)
        icon_box.append(self.icon_pick)
        self.rows = {}
        for r, (key, label, widget) in enumerate((
                ("text", "Text", self.text_entry), ("color", "Colour", self.color_dd), ("icon", "Icon", icon_box),
                ("icon_style", "Icon colour", self.style_dd), ("w", "Width (0 = automatic)", self.width_spin),
                ("action", "When tapped", self.action_dd), ("run", "Command", self.run_entry),
                ("open", "", self.open_button), ("key", "Key", self.key_dd), ("value", "Value", self.value_spin),
                ("hint", "", self.hint))):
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
                visible |= {"action"} | ({"open"} if "folder" in w else {"run"})
            if kind == "slider":
                visible |= {"run", "value", "hint"}
                self.hint.set_text("{value} in the command becomes the slider position, 0 to 100.")
            if kind == "bar":
                visible |= {"value"}
            self.text_entry.set_text(w.get("text", ""))
            self.color_dd.set_selected(COLOR_NAMES.index(w["color"]) if w.get("color") in COLORS else 0)
            self.icon_entry.set_text(w.get("icon", ""))
            self.style_dd.set_selected(STYLES.index(w["icon_style"]) if w.get("icon_style") in STYLES else 0)
            self.width_spin.set_value(w.get("w") or 0)
            self.action_dd.set_selected(1 if "folder" in w else 0)
            self.run_entry.set_text(command_text(w.get("run")))
            self.key_dd.set_selected(list(KEYCODES).index(w.get("key", "esc")))
            self.value_spin.set_value(w.get("value", 0))
        for key, (lab, widget) in self.rows.items():
            lab.set_visible(key in visible)
            widget.set_visible(key in visible)
        self.loading = False

    def on_prop(self, key):
        w = self.current()
        if self.loading or w is None:
            return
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
        elif key == "action":
            if self.action_dd.get_selected() == 1 and "folder" not in w:
                w.pop("run", None)
                w["folder"] = [{"type": "label", "text": "EMPTY"}]
            elif self.action_dd.get_selected() == 0 and "folder" in w:
                w.pop("folder")
            self.changed(select=self.index)
            return
        elif key == "key":
            w["key"] = list(KEYCODES)[self.key_dd.get_selected()]
        elif key == "value":
            w["value"] = int(self.value_spin.get_value())
        self.refresh_row_label()
        self.refresh_preview()
        self.schedule_save()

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
            return
        try:
            widgets, _ = core.build(self.obj["widgets"], [w["folder"] for w in self.trail], touchdeck_icons.resolve)
            layout = normalize_layout(widgets)
        except (ValueError, KeyError, TypeError) as e:
            self.set_status("Cannot draw this yet: %s" % e, error=True)
            return
        canvas = Canvas(2170, 60)
        draw(canvas, layout, set())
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
