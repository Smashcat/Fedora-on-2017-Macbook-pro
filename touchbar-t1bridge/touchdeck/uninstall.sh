#!/bin/bash
# Remove TouchDeck for the current user. No root needed.
#   bash touchdeck/uninstall.sh [--purge]
#     --purge   also delete your layouts and theme (~/.config/touchdeck). Without it they are kept.
# t1mux and its apps in ~/t1mux are left alone because they work without TouchDeck. To go back to the stock Touch Bar
# completely run  ~/t1mux/t1mux.sh off  afterwards.
set -u
[ "$(id -u)" -ne 0 ] || { echo "Run this as your normal user, not with sudo."; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/t1mux"
PURGE=0
for a in "$@"; do
  case "$a" in --purge) PURGE=1 ;; *) echo "unknown option: $a"; exit 1 ;; esac
done
if [ -z "${TOUCHDECK_NO_SYSTEMD:-}" ]; then
  systemctl --user disable --now touchdeck.service 2>&1 | tail -1
  rm -f "$HOME/.config/systemd/user/touchdeck.service"
  systemctl --user daemon-reload
fi
for f in "$HERE"/*.py "$HERE/touchdeck-focus.js" "$HERE/touchdeck-set"; do rm -f "$DEST/$(basename "$f")"; done
rm -f "$HOME/.local/bin/touchdeck-set" "$HOME/.local/share/applications/touchdeck-edit.desktop"
rm -rf "$HOME/.cache/touchdeck"
command -v update-desktop-database >/dev/null && update-desktop-database "$HOME/.local/share/applications" 2>/dev/null
if [ "$PURGE" = 1 ]; then
  rm -rf "$HOME/.config/touchdeck"
  echo "TouchDeck removed, including your layouts and theme."
else
  echo "TouchDeck removed. Your layouts and theme are still in ~/.config/touchdeck (delete the folder, or run this with --purge, to remove them)."
fi
