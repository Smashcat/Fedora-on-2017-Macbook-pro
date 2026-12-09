#!/bin/bash
# Switch the Touch Bar to the t1mux multiplexer, or back. No root needed.
#   ~/t1mux/t1mux.sh on      select t1mux as the renderer (the stock layout stays until an app takes over)
#   ~/t1mux/t1mux.sh off     back to the stock renderer only
#   ~/t1mux/t1mux.sh log     show the renderer log
SEL="$HOME/.config/t1bridge/renderer"
case "${1:-}" in
  on)  [ -x /usr/local/sbin/t1-touchbar ] || { echo "stock renderer /usr/local/sbin/t1-touchbar not found"; exit 1; }
       mkdir -p "$(dirname "$SEL")"; ln -sfn "$HOME/t1mux/t1mux.py" "$SEL"
       systemctl --user restart t1-touchbar.service; sleep 4
       journalctl --user -u t1-touchbar --no-pager --since "-12s" | tail -8
       echo; echo "Socket: ${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/t1mux.sock   Try: python3 ~/t1mux/t1mux-demo.py" ;;
  off) rm -f "$SEL"; systemctl --user restart t1-touchbar.service; sleep 3
       journalctl --user -u t1-touchbar --no-pager --since "-10s" | tail -5 ;;
  log) journalctl --user -u t1-touchbar --no-pager -n 40 ;;
  *)   sed -n 2,5p "$0" ;;
esac
