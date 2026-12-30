#!/bin/bash
# Install TouchDeck for the current user. No root needed; run it as yourself, not with sudo.
#   bash touchdeck/install.sh [--examples] [--no-start]
#     --examples   also copy the example layouts into ~/.config/touchdeck/layouts (never overwrites a file you have)
#     --no-start   copy everything but do not start the service
# It can be run again at any time to update. Undo it with touchdeck/uninstall.sh.
# Needs the Touch Bar stack (build.sh and t1stack.sh), Plasma, python3-dbus and python3-gobject.
set -u
[ "$(id -u)" -ne 0 ] || { echo "Run this as your normal user, not with sudo."; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
MUX="$HERE/../t1mux"
DEST="$HOME/t1mux"
EXAMPLES=0; START=1
for a in "$@"; do
  case "$a" in
    --examples) EXAMPLES=1 ;;
    --no-start) START=0 ;;
    *) echo "unknown option: $a"; sed -n 2,6p "$0"; exit 1 ;;
  esac
done
[ -f "$MUX/t1mux.py" ] && [ -f "$HERE/touchdeck.py" ] || { echo "Run this from a full copy of the touchbar-t1bridge folder."; exit 1; }
# NO_SYSTEMD=1 skips everything that touches the running desktop session (used by the tests)
SD=1; [ -n "${TOUCHDECK_NO_SYSTEMD:-}" ] && SD=0

warn() { echo "  note: $*"; }
echo "TouchDeck: checking what it needs"
python3 -c "import dbus, gi" 2>/dev/null || warn "python3-dbus and python3-gobject are missing:  sudo dnf install python3-dbus python3-gobject"
python3 -c "import gi; gi.require_version('Gtk','4.0')" 2>/dev/null || warn "GTK 4 for Python is missing, so the layout editor will not open (the daemon still works)"
python3 -c "import cairo, gi; gi.require_version('PangoCairo','1.0')" 2>/dev/null || warn "pycairo/PangoCairo is missing, so themes can only use the built-in pixel font"
command -v busctl >/dev/null || warn "busctl is missing (touchdeck-set and the Status command use it)"
[ -x /usr/local/sbin/t1-touchbar ] || warn "the Touch Bar stack is not installed yet (see the README: build.sh, then sudo bash t1stack.sh install)"

echo "TouchDeck: copying files to $DEST"
mkdir -p "$DEST" "$HOME/.local/bin" "$HOME/.config/systemd/user" "$HOME/.local/share/applications" "$HOME/.config/touchdeck/layouts"
cp "$MUX"/*.py "$MUX/t1mux.sh" "$DEST/"
mkdir -p "$DEST/apps"
cp "$MUX"/apps/*.py "$MUX/apps/README.md" "$DEST/apps/"
cp "$HERE"/*.py "$HERE/touchdeck-focus.js" "$HERE/touchdeck-set" "$DEST/"
chmod +x "$DEST/t1mux.sh" "$DEST/touchdeck-set"
cp "$HERE/touchdeck-set" "$HOME/.local/bin/touchdeck-set"
chmod +x "$HOME/.local/bin/touchdeck-set"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) warn "$HOME/.local/bin is not on your PATH, so touchdeck-set needs its full path" ;; esac

echo "TouchDeck: adding the editor to the application menu"
sed "s#HOME_PLACEHOLDER#$HOME#" "$HERE/touchdeck-edit.desktop" > "$HOME/.local/share/applications/touchdeck-edit.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database "$HOME/.local/share/applications" 2>/dev/null

if [ "$EXAMPLES" = 1 ]; then
  echo "TouchDeck: copying the example layouts (existing files are kept)"
  for f in "$HERE"/examples/*.json; do cp -n "$f" "$HOME/.config/touchdeck/layouts/"; done
fi

if [ "$SD" = 1 ]; then
  cp "$HERE/touchdeck.service" "$HOME/.config/systemd/user/touchdeck.service"
  systemctl --user daemon-reload
  if [ "$(readlink "$HOME/.config/t1bridge/renderer" 2>/dev/null)" != "$DEST/t1mux.py" ]; then
    echo "TouchDeck: selecting t1mux as the Touch Bar renderer (the Touch Bar restarts for a moment)"
    "$DEST/t1mux.sh" on >/dev/null || warn "could not select t1mux; run ~/t1mux/t1mux.sh on once the Touch Bar stack is installed"
  elif systemctl --user is-active t1-touchbar.service >/dev/null 2>&1; then
    systemctl --user restart t1-touchbar.service      # pick up an updated t1mux
  fi
  systemctl --user enable touchdeck.service 2>&1 | tail -1
  if [ "$START" = 1 ]; then
    systemctl --user restart touchdeck.service
    sleep 2
    systemctl --user is-active touchdeck.service >/dev/null && echo "TouchDeck: running" || echo "TouchDeck did not start; see: journalctl --user -u touchdeck.service -e"
  fi
fi
echo
echo "Done. Open the layout editor from the application menu (TouchDeck Layouts) or run:  python3 ~/t1mux/touchdeck-edit.py"
echo "Stop it:  systemctl --user stop touchdeck.service     Remove it:  bash $HERE/uninstall.sh"
