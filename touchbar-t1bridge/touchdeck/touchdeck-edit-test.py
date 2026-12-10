#!/usr/bin/env python3
"""Drives the TouchDeck editor in code (no clicking) and checks the files it writes. Needs a graphical session; skips without one.
Run:  python3 touchdeck-edit-test.py"""
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
    print("SKIP  editor: no graphical session")
    sys.exit(0)
loader = importlib.machinery.SourceFileLoader("tdedit", os.path.join(HERE, "touchdeck-edit.py"))
spec = importlib.util.spec_from_loader("tdedit", loader)
tdedit = importlib.util.module_from_spec(spec)
loader.exec_module(tdedit)
from gi.repository import GLib, Gtk   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print("%s  %s %s" % ("PASS" if ok else "FAIL", name, "" if ok else detail), flush=True)


def pump():
    ctx = GLib.MainContext.default()
    while ctx.pending():
        ctx.iteration(False)


def disk(d, fn):
    with open(os.path.join(d, fn)) as f:
        return json.load(f)


d = tempfile.mkdtemp(prefix="tdedit-")
with open(os.path.join(d, "one.json"), "w") as f:
    json.dump({"name": "One", "match": ["org.one"], "widgets": [{"type": "key", "key": "esc"}]}, f)
before = os.stat(os.path.join(d, "one.json")).st_mtime_ns

app = Gtk.Application(application_id="org.touchdeck.EditorTest")
app.register(None)
ed = tdedit.Editor(app, d)
pump()
check("editor: lists the layouts it finds", ed.curfile == "one.json" and list(ed.layouts) == ["one.json"])
ed.flush_save()
check("editor: opening a layout does not rewrite its file", os.stat(os.path.join(d, "one.json")).st_mtime_ns == before)

ed.kind.set_selected(0)
ed.add_widget()
pump()
check("editor: Add puts a new button in the row and selects it", len(ed.row_widgets()) == 2 and ed.index == 1 and ed.current()["type"] == "button")
ed.text_entry.set_text("GO")
ed.run_entry.set_text("konsole --new-tab")
ed.color_dd.set_selected(tdedit.COLOR_NAMES.index("blue"))
ed.icon_entry.set_text("utilities-terminal")
ed.width_spin.set_value(120)
pump()
w = ed.current()
check("editor: the form edits the widget", w["text"] == "GO" and w["run"] == "konsole --new-tab" and w["color"] == "blue"
      and w["icon"] == "utilities-terminal" and w["w"] == 120, w)
ed.flush_save()
saved = disk(d, "one.json")
check("editor: the change is saved as valid layout JSON", saved["widgets"][1]["text"] == "GO" and tdedit.core.load_file(os.path.join(d, "one.json")))
check("editor: the preview was drawn", ed.preview.get_paintable() is not None)

ed.icon_entry.set_text("")
ed.color_dd.set_selected(0)
ed.width_spin.set_value(0)
w = ed.current()
check("editor: clearing a field removes it from the file", "icon" not in w and "color" not in w and "w" not in w, w)

ed.kind.set_selected(1)
ed.add_widget()
check("editor: a folder button can be added", "folder" in ed.current())
ed.enter_folder()
check("editor: entering a folder shows its row", len(ed.trail) == 1 and ed.row_widgets()[0]["text"] == "EMPTY")
ed.kind.set_selected(0)
ed.add_widget()
ed.text_entry.set_text("INNER")
ed.leave_folder()
ed.flush_save()
saved = disk(d, "one.json")
check("editor: folder contents are saved", saved["widgets"][2]["folder"][1]["text"] == "INNER", saved)

ed.index = 0
ed.refill_widgets(select=0)
ed.move(1)
check("editor: moving a widget down reorders the row", ed.row_widgets()[1]["type"] == "key", ed.row_widgets()[:2])
ed.remove()
check("editor: Remove deletes the selected widget", len(ed.row_widgets()) == 2)

ed.match_entry.set_text("")
ed.flush_save()
check("editor: a layout with no app is not written", disk(d, "one.json")["match"] == ["org.one"])
ed.match_entry.set_text("org.one, one")
ed.title_entry.set_text("notes")
ed.name_entry.set_text("Renamed")
ed.flush_save()
saved = disk(d, "one.json")
check("editor: name, apps and title are saved", saved["name"] == "Renamed" and saved["match"] == ["org.one", "one"] and saved["title_contains"] == "notes", saved)

ed.on_picked_for_new({"resourceClass": "org.kde.kate", "caption": "x - Kate"})
pump()
check("editor: a picked window starts a layout for its class", ed.layouts[ed.curfile]["match"] == ["org.kde.kate"] and ed.curfile == "kate.json", ed.curfile)
check("editor: it is written to disk straight away", os.path.exists(os.path.join(d, "kate.json")))
ed.on_picked_for_new({"resourceClass": "org.kde.kate"})
check("editor: picking the same app twice makes a second file, not an overwrite", "kate-2.json" in ed.layouts)

ed.match_entry.set_text("org.test")
ed.on_picked_for_match({"resourceClass": "org.picked", "caption": "A window"})
check("editor: Pick window fills the App box", ed.match_entry.get_text() == "org.picked")

print("\n%d of %d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
