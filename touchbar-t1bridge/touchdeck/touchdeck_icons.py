"""Icons for TouchDeck buttons. An icon is either the name of a theme icon ("media-playback-start") or a path to an
image file (PNG, SVG, JPEG, ...). It is drawn at a fixed size, optionally turned white, and cached as a small
RGBA PNG, which is all the t1mux renderer can read.

  resolve(spec, style="auto") -> path of the cached PNG, or None if the icon cannot be found or read
  names(prefix="")            -> theme icon names, for pickers
  source(spec)                -> path of the original image for a spec (for showing it in a window)

style: "white"    every visible pixel becomes white (right for the dark Touch Bar)
       "original" keep the colours
       "auto"     white for symbolic and action icons, original for everything else
Needs python3-gobject (GdkPixbuf, which reads SVG too). Without it, resolve() returns None and buttons show text only.
"""
import hashlib
import os

SIZE = 36
THEMES = ("breeze-dark", "breeze", "Adwaita", "hicolor")
ROOTS = (os.path.expanduser("~/.local/share/icons"), "/usr/share/icons", "/usr/local/share/icons")
EXTS = (".svg", ".png")

try:
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
except (ImportError, ValueError):
    GdkPixbuf = None

_index = None
_made = {}


def cache_dir():
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "touchdeck", "icons")


def _build_index():
    """name -> best file, over the themes in THEMES. Larger and scalable images win; the earlier theme wins ties."""
    best = {}
    for ti, theme in enumerate(THEMES):
        for root in ROOTS:
            base = os.path.join(root, theme)
            for dirpath, _dirs, files in os.walk(base):
                rel = os.path.relpath(dirpath, base)
                size = 4096 if "scalable" in rel else max([int(p) for p in rel.replace("@", "/").split(os.sep) if p.isdigit()] or [0])
                for f in files:
                    stem, ext = os.path.splitext(f)
                    if ext not in EXTS:
                        continue
                    score = (-ti, min(size, 64) if size != 4096 else 64, ext == ".svg")
                    for name in {stem, stem[:-9] if stem.endswith("-symbolic") else stem}:
                        if name not in best or score > best[name][0]:
                            best[name] = (score, os.path.join(dirpath, f))
    return {k: v[1] for k, v in best.items()}


def _theme_index():
    global _index
    if _index is None:
        _index = _build_index()
    return _index


def names(prefix=""):
    return sorted(n for n in _theme_index() if n.startswith(prefix))


def source(spec):
    """The image file a spec points at, or None."""
    if not isinstance(spec, str) or not spec:
        return None
    path = os.path.expanduser(spec)
    if os.sep in path or path.endswith(EXTS + (".jpg", ".jpeg", ".webp")):
        return path if os.path.isfile(path) else None
    return _theme_index().get(spec)


def resolve(spec, style="auto", size=SIZE):
    if GdkPixbuf is None:
        return None
    src = source(spec)
    if not src:
        return None
    try:
        stamp = os.stat(src).st_mtime_ns
    except OSError:
        return None
    white = style == "white" or (style == "auto" and ("/actions/" in src or src.endswith("-symbolic.svg")))
    key = hashlib.sha1(("%s|%s|%s|%s" % (src, stamp, size, white)).encode()).hexdigest()[:16]
    if key in _made and os.path.exists(_made[key]):
        return _made[key]
    out = os.path.join(cache_dir(), key + ".png")
    if not os.path.exists(out):
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_size(src, size, size)
            if not pb.get_has_alpha():
                pb = pb.add_alpha(False, 0, 0, 0)
            if white:
                pb = _whiten(pb)
            os.makedirs(cache_dir(), exist_ok=True)
            tmp = out + ".tmp"
            pb.savev(tmp, "png", [], [])
            os.replace(tmp, out)
        except Exception:                 # GLib.Error, OSError: an unreadable or broken image just has no icon
            return None
    _made[key] = out
    return out


def _whiten(pb):
    w, h, stride, n = pb.get_width(), pb.get_height(), pb.get_rowstride(), pb.get_n_channels()
    px = bytearray(pb.get_pixels())
    for y in range(h):
        for x in range(w):
            i = y * stride + x * n
            px[i] = px[i + 1] = px[i + 2] = 255
    from gi.repository import GLib
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(px)), GdkPixbuf.Colorspace.RGB, True, 8, w, h, stride)
