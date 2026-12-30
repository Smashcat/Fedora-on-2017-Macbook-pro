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
TMP = tempfile.mkdtemp(prefix="tdedit-")
os.environ["T1MUX_SOCKET"] = os.path.join(TMP, "none.sock")      # never touch the real Touch Bar from a test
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
check("editor: adding a folder button opens it for editing", len(ed.trail) == 1 and "folder" in ed.trail[0])
check("editor: the folder's row starts with a placeholder", ed.row_widgets()[0]["text"] == "EMPTY")
ed.leave_folder()
ed.widget_list.select_row(ed.widget_list.get_row_at_index(len(ed.row_widgets()) - 1))
check("editor: selecting a folder button does not open it, so it can be removed", len(ed.trail) == 0 and "folder" in ed.current()
      and not ed.widget_list.get_activate_on_single_click())
n = len(ed.row_widgets())
ed.remove()
check("editor: a folder button can be removed", len(ed.row_widgets()) == n - 1)
ed.kind.set_selected(1)
ed.add_widget()
ed.leave_folder()
ed.widget_list.select_row(ed.widget_list.get_row_at_index(len(ed.row_widgets()) - 1))
ed.enter_folder()
check("editor: a folder can be re-entered from the list", len(ed.trail) == 1)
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

# ---- data sources
ed.name_entry.set_text("Src")
ed.kind.set_selected(tdedit.KINDS.index("Bar"))
ed.add_widget()
w = ed.current()
check("editor: a new bar is wired to the CPU by default", w["source"] == "cpu" and "{value}" in w["text"], w)
ed.src_dd.set_selected(1 + tdedit.SRC_BUILTIN.index("memory"))
check("editor: choosing a built-in changes the source", ed.current()["source"] == "memory", ed.current())
ed.src_dd.set_selected(1 + len(tdedit.SRC_BUILTIN))              # "Output of a command"
ed.src_arg.set_text("cat /run/user/1000/kps")
ed.src_max.set_text("15")
w = ed.current()
check("editor: a command source with a range", w["source"] == {"command": "cat /run/user/1000/kps", "max": 15}, w["source"])
check("editor: the source boxes are showing for it", ed.src_arg.get_visible() and ed.src_max.get_visible() and not ed.value_spin.get_visible())
ed.src_dd.set_selected(1 + len(tdedit.SRC_BUILTIN) + 2)          # "Pushed by a program"
ed.src_arg.set_text("keys")
check("editor: a push source", ed.current()["source"] == {"push": "keys", "max": 15} or ed.current()["source"] == {"push": "keys"}, ed.current()["source"])
ed.flush_save()
ok = tdedit.core.load_file(os.path.join(d, ed.curfile))
check("editor: a layout with sources saves and loads", ok and ok.widgets[-1]["source"]["push"] == "keys")
ed.kind.set_selected(tdedit.KINDS.index("Slider"))
ed.add_widget()
check("editor: a new slider is wired to the volume and needs no command", ed.current()["source"] == "volume" and "run" not in ed.current())
ed.src_dd.set_selected(0)
check("editor: Fixed value removes the source", "source" not in ed.current() and ed.value_spin.get_visible())
ed.src_dd.set_selected(1 + len(tdedit.SRC_BUILTIN))
ed.src_arg.set_text("")
ed.flush_save()
check("editor: an empty command is not saved", tdedit.core.load_file(os.path.join(d, ed.curfile)).widgets[-1].get("source") != {"command": ""})

# ---- apps
ed.src_dd.set_selected(0)                                # undo the half-filled command above, so it saves again
ed.kind.set_selected(tdedit.KINDS.index("App button"))
ed.add_widget()
pump()
w = ed.current()
check("editor: an app button starts with the stocks demo", w["app"].endswith("t1mux-stocks.py") and w["app"].startswith("python3 ")
      and "run" not in w and ed.app_entry.get_visible() and not ed.run_entry.get_visible(), w)
ed.app_entry.set_text("python3 ~/t1mux/apps/t1mux-system.py")
ed.flush_save()
saved = tdedit.core.load_file(os.path.join(d, ed.curfile))
check("editor: the app command is saved", saved.widgets[-1]["app"] == "python3 ~/t1mux/apps/t1mux-system.py", saved.widgets[-1])
ed.action_dd.set_selected(0)
check("editor: Run a command keeps the command", ed.current().get("run") == "python3 ~/t1mux/apps/t1mux-system.py" and "app" not in ed.current())
ed.action_dd.set_selected(2)
check("editor: and back to an app", ed.current().get("app") == "python3 ~/t1mux/apps/t1mux-system.py" and "run" not in ed.current())
ed.app_entry.set_text("")
ed.flush_save()
check("editor: an empty app is not saved", tdedit.core.load_file(os.path.join(d, ed.curfile)).widgets[-1]["app"] != "")
ed.app_entry.set_text("konsole")
ed.flush_save()
check("editor: a chosen file becomes a command", tdedit.app_command(os.path.expanduser("~/a b.py")) == "python3 '~/a b.py'"
      and tdedit.app_command("/usr/bin/x") == "/usr/bin/x")

# ---- theme
ed.open_theme()
pump()
check("editor: the theme window opens", True)
ed.set_theme({"radius": 12, "colors": {"button": "#203040"}, "font": tdedit.themes.fonts()[0] if tdedit.themes.fonts() else "pixel"})
ed.save_theme()
saved = tdedit.themes.load(tdedit.themes.theme_path(d))
check("editor: a theme change is saved next to the layouts", saved["radius"] == 12 and saved["colors"] == {"button": "#203040"}, saved)
check("editor: the preview is redrawn with it", ed.preview.get_paintable() is not None)
ed.set_theme({"radius": 99})
check("editor: a bad theme is refused and the old one stays", ed.theme["radius"] == 12)
ed.set_theme(dict(tdedit.themes.DEFAULT))
ed.save_theme()

# ---- the real Touch Bar: against t1mux and the fake hardware
import subprocess
HW, APP = os.path.join(TMP, "hw.sock"), os.path.join(TMP, "app.sock")
fake = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "t1mux", "t1fakehw.py"), HW], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
fake.stdout.readline()
mux = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "t1mux", "t1mux.py")],
                       env=dict(os.environ, T1MUX_SOCKET=APP, T1MUX_HW_SOCKET=HW, T1MUX_BUILTIN="/bin/true"))
import time
try:
    for _ in range(100):
        if os.path.exists(APP):
            break
        time.sleep(0.05)
    os.environ["T1MUX_SOCKET"] = APP
    ed2 = tdedit.Editor(app, d)
    ed2.layout_list.select_row(ed2.layout_list.get_row_at_index(1))
    ed2.add_widget()
    end = time.time() + 5
    held = False
    while time.time() < end and not held:
        pump()
        fake.stdin.write("status\n")
        fake.stdin.flush()
        held = "connected=1" in fake.stdout.readline()
        time.sleep(0.1)
    check("editor: the layout being edited is shown on the Touch Bar", ed2.held and held)
    ed2.text_entry.set_text("LIVE")
    pump()
    check("editor: editing sends the change to the Touch Bar (no error from t1mux)", ed2.client is not None and ed2.held)
    fake.stdin.write("down 1 20 30\n")          # tap BACK
    fake.stdin.flush()
    fake.stdout.readline()
    end = time.time() + 5
    while time.time() < end and ed2.held:
        pump()
        time.sleep(0.05)
    fake.stdin.write("up 1\n")
    fake.stdin.flush()
    fake.stdout.readline()
    ed2.refresh_preview()                        # what the once-a-second tick does
    check("editor: BACK stays put, the live redraw does not take the bar back", not ed2.held and ed2.backed_out)
    ed2.text_entry.set_text("AGAIN")
    pump()
    check("editor: the next edit shows it on the bar again", ed2.held)
    ed2.release_bar()
    check("editor: closing lets go of the Touch Bar", not ed2.held)
finally:
    mux.terminate()
    fake.terminate()

print("\n%d of %d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
