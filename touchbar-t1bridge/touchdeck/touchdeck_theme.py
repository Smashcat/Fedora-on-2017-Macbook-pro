"""The look shared by every TouchDeck layout: font, how round the widgets are, and the default colours.

It lives in one file, ~/.config/touchdeck/theme.json (next to the layouts folder), and every key is optional:

    {"font": "Cantarell",          the font family; "pixel" is the built-in blocky font (the default)
     "font_size": 24,              pixels, 10 to 40 (system fonts only)
     "bold": false,                (system fonts only)
     "uppercase": true,            show text in capitals, as the pixel font does
     "radius": 8,                  how rounded the widgets are, 0 (square) to 30
     "colors": {"button": "#22222a", "bar_fill": "#4660e6"},   defaults for widgets that have no colour of their own
     "palette": {"blue": "#3050e0"}}                           change what the named colours look like

Colour names for "colors": button border bar_fill bar_track text label_text pressed pressed_text background.
A system font is drawn by TouchDeck itself (Pango) into small images that t1mux paints in place of its pixel font;
without python3-gobject and pycairo the pixel font is used.
"""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
for _p in (HERE, os.path.join(HERE, "..", "t1mux")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import json                                              # noqa: E402

from t1mux import TEXT_MAX_H, TEXT_MAX_W, normalize_theme   # noqa: E402

PIXEL = "pixel"
DEFAULT = {"font": PIXEL, "font_size": 24, "bold": False, "uppercase": True, "radius": 0, "colors": {}, "palette": {}}

try:
    import cairo
    import gi
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo
except (ImportError, ValueError):
    cairo = None


def theme_path(layouts_dir):
    return os.path.join(os.path.dirname(os.path.abspath(layouts_dir)), "theme.json")


def cache_dir():
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "touchdeck", "text")


def check(obj):
    """The theme with defaults filled in. Raises ValueError for anything that is not usable."""
    if not isinstance(obj, dict):
        raise ValueError("the theme must be one JSON object")
    unknown = set(obj) - set(DEFAULT)
    if unknown:
        raise ValueError("unknown theme setting: %s" % ", ".join(sorted(unknown)))
    t = dict(DEFAULT, **obj)
    if not isinstance(t["font"], str) or not 1 <= len(t["font"]) <= 80:
        raise ValueError("font must be a font family name, or %r" % PIXEL)
    for key, lo, hi in (("font_size", 10, 40), ("radius", 0, 30)):
        if isinstance(t[key], bool) or not isinstance(t[key], int) or not lo <= t[key] <= hi:
            raise ValueError("%s must be a whole number from %d to %d" % (key, lo, hi))
    for key in ("bold", "uppercase"):
        if not isinstance(t[key], bool):
            raise ValueError("%s must be true or false" % key)
    normalize_theme({"radius": t["radius"], "colors": t["colors"], "palette": t["palette"]})   # colour names and values
    return t


def load(path):
    """The theme in a file; the default when there is no file. Raises ValueError if the file is wrong."""
    try:
        with open(path, encoding="utf-8") as f:
            return check(json.load(f))
    except FileNotFoundError:
        return dict(DEFAULT)
    except json.JSONDecodeError as e:
        raise ValueError("not valid JSON: %s" % e)


def save(path, theme):
    t = check(theme)
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(t, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def protocol(theme):
    """What t1mux is sent: rounding and colours, or None when they are all default."""
    back = text_image(theme, "BACK")                        # the BACK button follows the font too
    if not (theme["radius"] or theme["colors"] or theme["palette"] or back):
        return None
    out = {"radius": theme["radius"], "colors": theme["colors"], "palette": theme["palette"]}
    if back:
        out["back_img"] = back
    return out


def fonts():
    """Installed font family names, for a picker."""
    if cairo is None:
        return []
    return sorted({f.get_name() for f in PangoCairo.font_map_get_default().list_families()}, key=str.lower)


def text_image(theme, text):
    """Path of a PNG of text in the theme's font (white on transparent, for t1mux to tint), or None for the pixel font,
    when there is no text, or when it cannot be drawn."""
    if cairo is None or theme["font"] == PIXEL or not text:
        return None
    if theme["uppercase"]:
        text = text.upper()
    key = hashlib.sha1(("%s|%s|%s|%s" % (theme["font"], theme["font_size"], theme["bold"], text)).encode()).hexdigest()[:20]
    out = os.path.join(cache_dir(), key + ".png")
    if os.path.exists(out):
        return out
    try:
        probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        layout = PangoCairo.create_layout(probe)
        desc = Pango.FontDescription()
        desc.set_family(theme["font"])
        desc.set_weight(Pango.Weight.BOLD if theme["bold"] else Pango.Weight.NORMAL)
        desc.set_absolute_size(theme["font_size"] * Pango.SCALE)
        layout.set_font_description(desc)
        layout.set_text(text, -1)
        _ink, logical = layout.get_pixel_extents()
        w, h = min(TEXT_MAX_W, logical.width + 2), min(TEXT_MAX_H, logical.height + 2)
        if w < 1 or h < 1:
            return None
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        ctx = cairo.Context(surface)
        ctx.set_source_rgba(1, 1, 1, 1)
        ctx.move_to(1, (h - logical.height) // 2)
        PangoCairo.show_layout(ctx, layout)
        os.makedirs(cache_dir(), exist_ok=True)
        prune()
        tmp = out + ".tmp"
        surface.write_to_png(tmp)
        os.replace(tmp, out)
        return out
    except Exception:                      # a font or drawing problem just means this text uses the pixel font
        return None


def prune(keep=600):
    """Live numbers make many one-off images; drop the oldest when there are too many."""
    try:
        files = [os.path.join(cache_dir(), f) for f in os.listdir(cache_dir()) if f.endswith(".png")]
        if len(files) > keep:
            for f in sorted(files, key=os.path.getmtime)[:len(files) - keep // 2]:
                os.unlink(f)
    except OSError:
        pass
