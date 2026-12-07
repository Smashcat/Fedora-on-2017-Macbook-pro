#!/usr/bin/env bash
# Install the ported T1 Touch Bar driver (DKMS) + boot-time handover service. Run as root.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VER=$(sed -n 's/^PACKAGE_VERSION="\(.*\)"/\1/p' "$SRC/dkms.conf")
NAME=appleibridge

echo "==> Removing leftovers from the old out-of-tree driver attempt (if any)"
dkms remove applespi/0.1 --all >/dev/null 2>&1 || true
rm -rf /usr/src/applespi-0.1 /var/lib/dkms/applespi

echo "==> Installing $NAME/$VER with DKMS"
dkms remove "$NAME/$VER" --all >/dev/null 2>&1 || true
rm -rf "/usr/src/$NAME-$VER"
mkdir -p "/usr/src/$NAME-$VER"
cp "$SRC"/*.c "$SRC"/*.h "$SRC/Makefile" "$SRC/dkms.conf" "/usr/src/$NAME-$VER/"
dkms add "$NAME/$VER"
dkms build "$NAME/$VER"
dkms install "$NAME/$VER" --force

echo "==> Installing boot-time handover service"
cat >/usr/local/sbin/touchbar-handover.sh <<'EOS'
#!/bin/sh
# The Touch Bar driver needs both iBridge HID interfaces. The kernel's hid-sensor-hub grabs
# the second one at boot, so move it to apple-ibridge-hid. (Device numbers change per boot.)
modprobe apple_ibridge 2>/dev/null
modprobe apple_ib_tb 2>/dev/null
i=0
while [ $i -lt 30 ]; do
  ls /sys/bus/hid/devices/0003:05AC:8600.* >/dev/null 2>&1 && [ -d /sys/bus/hid/drivers/apple-ibridge-hid ] && break
  sleep 1; i=$((i+1))
done
for d in /sys/bus/hid/devices/0003:05AC:8600.*; do
  [ -e "$d" ] || continue
  n=$(basename "$d")
  if [ "$(basename "$(readlink "$d/driver" 2>/dev/null)")" = "hid-sensor-hub" ]; then
    echo "$n" > /sys/bus/hid/drivers/hid-sensor-hub/unbind
    echo "$n" > /sys/bus/hid/drivers/apple-ibridge-hid/bind
    echo "touchbar-handover: moved $n to apple-ibridge-hid"
  fi
done
exit 0
EOS
chmod +x /usr/local/sbin/touchbar-handover.sh
cat >/etc/systemd/system/touchbar-handover.service <<'EOS'
[Unit]
Description=Hand iBridge HID interfaces to the Touch Bar driver
After=systemd-modules-load.service
Wants=systemd-modules-load.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/touchbar-handover.sh

[Install]
WantedBy=multi-user.target
EOS
systemctl daemon-reload
systemctl enable touchbar-handover.service
systemctl restart touchbar-handover.service || true
echo
dkms status | grep "$NAME" || true
echo "Done. Touch Bar function keys should be active now and after every reboot."
