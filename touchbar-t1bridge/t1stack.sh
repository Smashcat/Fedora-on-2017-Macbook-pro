#!/bin/bash
# Permanent t1bridge Touch Bar stack for a T1 MacBook Pro on Fedora. Run as root:  sudo bash t1stack.sh <command>
#
#   install    build the kernel modules with DKMS (they rebuild for new kernels), add a "Touch Bar" boot entry
#              for the running kernel, install the sleep hook and the camera unit, and hook kernel-install so every
#              new kernel gets its own entry. Does NOT change the default boot entry.
#   update K   (used by kernel-install) make the boot entry + initramfs for kernel K, if its modules built
#   default on|off   make the Touch Bar entry the default boot entry, or put the normal entry back
#   status     show what is installed and which entry is the default
#   uninstall  remove everything this script added (and put the normal entry back as default)
#
# Run build.sh first (as your normal user). It fetches and builds everything into $T1_WORK
# (default: ~/t1bridge-build) and this script installs from there.
#
# Safety:
#  - The normal (old-stack) entry for every kernel is never modified. It stays in the GRUB menu as the fallback.
#  - If the modules fail to build for a new kernel, no Touch Bar entry is made for it and the default falls back
#    to that kernel's normal entry (the old stack, which works).
set -uo pipefail

VER=1
SRC_DIR=/usr/src/t1stack-$VER
STATE=/etc/t1stack
FLAG=$STATE/default
CTL=/usr/local/sbin/t1stack-ctl
PLUGIN=/etc/kernel/install.d/98-t1stack.install
HOOK=/usr/lib/systemd/system-sleep/t1socw-hook
UVC_UNIT=/etc/systemd/system/t1-uvc.service
OLD_UVC_UNIT=/etc/systemd/system/t1-trial-uvc.service
LOOP_CONF=/etc/modprobe.d/t1stack-v4l2loopback.conf
ENTRY_DIR=/boot/loader/entries
SBIN=/usr/local/sbin
UNIT_DIR=/etc/systemd/system
BLACKLIST_CONF=/etc/modprobe.d/t1stack.conf
UDEV_FLAG=/etc/udev/rules.d/38-t1trial.rules
UDEV_MUX=/etc/udev/rules.d/39-usbmuxd.rules
UDEV_MUX_SRC=/usr/lib/udev/rules.d/39-usbmuxd.rules
UDEV_DRM=/etc/udev/rules.d/99-zz-t1bridge-touchbar.rules
USER_UNIT=/etc/systemd/user/t1-touchbar.service
USER_DROPIN=/etc/systemd/user/t1-touchbar.service.d
PROVIDER=/usr/local/libexec/t1-desktop-provider
ARGS="module_blacklist=apple_ibridge,apple_ib_tb,uvcvideo,cdc_ncm,hid_sensor_hub rd.driver.pre=t1_cfgsel,appletbdrm systemd.mask=touchbar-handover.service t1trial=1"
# (t1trial=1 is the on-switch the installed t1bridge units and udev rules look for; the name is historical.)

say() { printf '\n== %s\n' "$*"; }
die() { printf 'STOP: %s\n' "$*" >&2; exit 1; }
need_root() { [ "$(id -u)" = 0 ] || die "run this with sudo"; }

entry_id()   { echo "t1stack-$1"; }
entry_file() { echo "$ENTRY_DIR/t1stack-$1.conf"; }
initrd_file(){ echo "/boot/initramfs-$1-t1stack.img"; }

normal_entry() {   # the normal boot entry for kernel $1 (not rescue, not one of ours)
  local f
  for f in "$ENTRY_DIR"/*.conf; do
    case "$f" in */t1stack-*|*/t1trial-*) continue ;; esac
    grep -q "^linux .*vmlinuz-$1\$" "$f" 2>/dev/null && { echo "$f"; return 0; }
  done
  return 1
}

normal_id() { basename "$(normal_entry "$1")" .conf; }

modules_built() {   # true when DKMS has all five modules installed for kernel $1
  local m
  for m in t1_cfgsel appletbdrm uvcvideo_t1 v4l2loopback acpi_call; do
    modinfo -k "$1" -n "$m" >/dev/null 2>&1 || return 1
  done
  case $(dkms status -m t1stack -v "$VER" -k "$1" 2>/dev/null) in *installed*) return 0 ;; *) return 1 ;; esac
}

make_entry() {   # make the initramfs and boot entry for kernel $1
  local k=$1 src ef initrd contents
  src=$(normal_entry "$k") || { echo "t1stack: no normal boot entry for $k"; return 1; }
  modules_built "$k" || { echo "t1stack: modules are not built for $k; no Touch Bar entry"; return 1; }
  ef=$(entry_file "$k"); initrd=$(initrd_file "$k")
  depmod -a "$k"
  # --hostonly keeps it close to the normal image; brcmfmac is omitted because loading it inside the initramfs
  # without its helper module crashed the Wi-Fi firmware in the first trial.
  dracut --force --hostonly --kver "$k" --add-drivers "t1_cfgsel appletbdrm" \
         --omit-drivers "brcmfmac brcmfmac_wcc brcmutil" "$initrd" || { echo "t1stack: dracut failed for $k"; rm -f "$initrd"; return 1; }
  contents=$(lsinitrd "$initrd" 2>/dev/null)
  case $contents in *t1_cfgsel*) ;; *) echo "t1stack: t1_cfgsel missing from the initramfs"; rm -f "$initrd"; return 1 ;; esac
  case $contents in *appletbdrm*) ;; *) echo "t1stack: appletbdrm missing from the initramfs"; rm -f "$initrd"; return 1 ;; esac
  if printf '%s\n' "$contents" | grep -i -E 'brcm[a-z_-]*\.ko' >/dev/null; then echo "t1stack: a brcm module is in the initramfs"; rm -f "$initrd"; return 1; fi
  chmod 0600 "$initrd"
  cp -p "$src" "$ef"
  sed -i -E \
    -e "s#^title .*#title Fedora - Touch Bar stack (t1bridge)#" \
    -e "s#^version .*#version $k-t1#" \
    -e "/^initrd /s#initramfs-[^ ]*\\.img#initramfs-$k-t1stack.img#" \
    -e "s#^options (.*)#options \\1 $ARGS#" \
    -e "/^grub_users/d" "$ef"
  grep -q "^options .*t1trial=1" "$ef" && grep -q "initramfs-$k-t1stack.img" "$ef" || { echo "t1stack: entry not built correctly"; rm -f "$ef" "$initrd"; return 1; }
  echo "t1stack: boot entry ready for $k"
}

remove_entry() { rm -f "$(entry_file "$1")" "$(initrd_file "$1")"; }

set_default() {   # make the right entry the default for kernel $1: ours if enabled and present, else the normal one
  local k=$1 id
  if [ -f "$FLAG" ] && [ -f "$(entry_file "$k")" ]; then id=$(entry_id "$k")
  else id=$(normal_id "$k") || return 0; fi
  grub2-set-default "$id" 2>/dev/null && echo "t1stack: default boot entry is now $id"
}

write_hook() {
  cat > "$HOOK" <<'HOOK'
#!/bin/bash
# t1bridge stack only: after wake, cycle the Touch Bar panel power (ACPI ASOC.SOCW 0 then 1). Without this the
# panel stays dark after sleep on a MacBookPro14,3 (see standardagents/t1bridge#68). Does nothing on other boots.
grep -q t1trial /proc/cmdline || exit 0
M='\_SB.PCI0.XHC1.RHUB.ASOC.SOCW'
[ -e /proc/acpi/call ] || modprobe acpi_call 2>/dev/null || exit 0
case "$1" in
  post)
    sleep 3
    echo "$M 0x0" > /proc/acpi/call; logger -t t1socw "SOCW 0 -> $(tr -d '\0' < /proc/acpi/call)"
    sleep 2
    echo "$M 0x1" > /proc/acpi/call; logger -t t1socw "SOCW 1 -> $(tr -d '\0' < /proc/acpi/call)"
    ;;
esac
exit 0
HOOK
  chmod 0755 "$HOOK"
  chcon --reference=/usr/lib/systemd/system-sleep/macbook-sleep-hook "$HOOK" 2>/dev/null || true
}

write_plugin() {
  install -d "$(dirname "$PLUGIN")"
  cat > "$PLUGIN" <<PLG
#!/bin/sh
# kernel-install plugin: give each new kernel a Touch Bar boot entry (see $CTL)
case "\$1" in
  add)    $CTL update "\$2" ;;
  remove) $CTL remove-entry "\$2" ;;
esac
exit 0
PLG
  chmod 0755 "$PLUGIN"
}

write_uvc_unit() {
  cat > "$LOOP_CONF" <<'CONF'
# t1stack: the virtual camera that the on-demand T1 camera bridge feeds
options v4l2loopback devices=1 video_nr=10 exclusive_caps=1 card_label="FaceTime HD Camera"
CONF
  cat > "$UVC_UNIT" <<'UNIT'
[Unit]
Description=t1bridge: load the patched uvcvideo for the T1 camera and the virtual camera
ConditionKernelCommandLine=t1trial
After=systemd-udevd.service systemd-modules-load.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/modprobe -a uvc videobuf2-vmalloc videobuf2-v4l2
ExecStart=/usr/sbin/modprobe uvcvideo_t1
ExecStart=/usr/sbin/modprobe v4l2loopback
ExecStop=-/usr/sbin/rmmod v4l2loopback
ExecStop=-/usr/sbin/rmmod uvcvideo_t1
[Install]
WantedBy=multi-user.target
UNIT
  chmod 0644 "$UVC_UNIT" "$LOOP_CONF"
}

install_userspace() {   # the t1-touchbar programs, group, units, udev rules; $1 = built t1bridge source tree
  local rs=$1 user=${SUDO_USER:-}
  [ -x "$rs/target/release/t1-touchbar-hw" ] && [ -x "$rs/target/release/t1-touchbar" ] || die "programs not built in $rs; run build.sh first"
  getent group t1bridge >/dev/null || groupadd -r t1bridge
  [ -n "$user" ] && usermod -aG t1bridge "$user"
  install -m 0755 "$rs/target/release/t1-touchbar-hw" "$SBIN/t1-touchbar-hw"
  install -m 0755 "$rs/target/release/t1-touchbar" "$SBIN/t1-touchbar"
  sed "s#/usr/lib/t1bridge/t1-touchbar-hw#$SBIN/t1-touchbar-hw#" "$rs/systemd/t1-touchbar-hw.service" > "$UNIT_DIR/t1-touchbar-hw.service"
  install -m 0644 "$rs/systemd/t1-touchbar-hw.socket" "$UNIT_DIR/t1-touchbar-hw.socket"
  # Display seat rule: only matches a DRM device on the T1 in configuration 2.
  install -m 0644 "$rs/systemd/99-zz-t1bridge-touchbar.rules" "$UDEV_DRM"
  # Sets t1trial=1 for udev events only when the kernel command line has t1trial.
  printf '%s\n' '# t1stack: set t1trial=1 for udev events only when the kernel command line contains t1trial.' 'IMPORT{cmdline}="t1trial"' > "$UDEV_FLAG"
  # usbmuxd's rule forces the T1 back to configuration 1 on every "add". Copy it to /etc (which takes precedence)
  # and skip that one line when t1trial is set.
  [ -f "$UDEV_MUX_SRC" ] || die "$UDEV_MUX_SRC not found"
  sed -E '/ENV\{PRODUCT\}=="5ac\/8600\/\*", ACTION=="add"/ s/^SUBSYSTEM=="usb",/ENV{t1trial}!="1", SUBSYSTEM=="usb",/' "$UDEV_MUX_SRC" > "$UDEV_MUX"
  [ "$(grep -c 'ENV{t1trial}!="1"' "$UDEV_MUX")" = 1 ] || { rm -f "$UDEV_MUX"; die "could not patch the usbmuxd rule (package rules changed?)"; }
  chmod 0644 "$UDEV_FLAG" "$UDEV_MUX"
  # The modules are not auto-loaded in a normal boot; the Touch Bar entry loads them from the initramfs.
  printf '%s\n' '# t1stack: do not auto-load; the Touch Bar boot entry loads these with rd.driver.pre' \
    'blacklist t1_cfgsel' 'blacklist appletbdrm' > "$BLACKLIST_CONF"
  udevadm control --reload
  # Renderer user service, active only when the kernel command line has t1trial.
  sed "s#/usr/lib/t1bridge/t1-touchbar#$SBIN/t1-touchbar#" "$rs/systemd/user/t1-touchbar.service" > "$USER_UNIT"
  install -d "$USER_DROPIN"
  printf '[Unit]\nConditionKernelCommandLine=t1trial\n' > "$USER_DROPIN/trial.conf"
  # Volume, mute and media keys on the built-in Touch Bar (T1Bridge ships no provider of its own).
  install -D -m 0755 "$(dirname "$(readlink -f "$0")")/t1-desktop-provider" "$PROVIDER" || die "t1-desktop-provider not found next to this script"
  printf '[Service]\nEnvironment=T1BRIDGE_DESKTOP_PROVIDER=%s\n' "$PROVIDER" > "$USER_DROPIN/provider.conf"
  systemctl --global enable t1-touchbar.service
  systemctl daemon-reload
}

do_install() {
  need_root
  say "Checks"
  local model; model=$(cat /sys/class/dmi/id/product_name)
  case $model in
    MacBookPro14,3) ;;
    MacBookPro13,2|MacBookPro13,3|MacBookPro14,2) echo "Note: $model has the same T1 chip but this stack has had little or no testing on it." ;;
    *) die "not a T1 MacBook Pro (13,2 13,3 14,2 14,3): $model" ;;
  esac
  command -v dkms >/dev/null || die "dkms is not installed"
  command -v dracut >/dev/null || die "dracut is not installed"
  [ -d "/lib/modules/$(uname -r)/build" ] || die "kernel-devel for $(uname -r) is not installed"
  local work="${T1_WORK:-$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)/t1bridge-build}"
  local srctree="$work/t1stack-$VER" rs="$work/t1bridge"
  [ -f "$srctree/dkms.conf" ] || die "$srctree not found; run build.sh first (as your normal user, not with sudo)"
  [ -x "$rs/target/release/t1-touchbar-hw" ] || die "$rs/target/release/t1-touchbar-hw not found; run build.sh first"
  normal_entry "$(uname -r)" >/dev/null || die "no normal boot entry for $(uname -r)"
  echo "default boot entry now: $(grub2-editenv list 2>/dev/null | grep '^saved_entry=')"
  echo "grub timeout settings: $(grep -E '^GRUB_(TIMEOUT|TIMEOUT_STYLE)' /etc/default/grub | paste -sd' ')"

  say "1/6 Kernel modules with DKMS"
  # DKMS rebuilds the normal initramfs, and that could pull in the Wi-Fi driver without its helper module, which
  # crashes the card's firmware at boot. Keep it out.
  install -d /etc/dracut.conf.d
  echo 'omit_drivers+=" brcmfmac brcmfmac_wcc brcmutil "' >/etc/dracut.conf.d/50-macbook-brcmfmac.conf
  if dkms status -m t1stack 2>/dev/null | grep -q t1stack; then dkms remove "t1stack/$VER" --all >/dev/null 2>&1; fi
  rm -rf "$SRC_DIR"; install -d "$SRC_DIR"
  cp -a "$srctree/." "$SRC_DIR/"
  ( cd "$SRC_DIR" && make clean >/dev/null 2>&1 || true )
  find "$SRC_DIR" \( -name '*.o' -o -name '*.ko' -o -name '*.mod*' -o -name '*.cmd' -o -name 'modules.order' -o -name 'Module.symvers' \) -delete 2>/dev/null
  dkms add "$SRC_DIR" || die "dkms add failed"
  dkms build "t1stack/$VER" || die "dkms build failed (nothing else was changed)"
  dkms install "t1stack/$VER" --force || die "dkms install failed"
  # the copies the trial script put in updates/t1bridge are now duplicates
  rm -rf "/lib/modules/$(uname -r)/updates/t1bridge"
  depmod -a
  modinfo -n t1_cfgsel appletbdrm uvcvideo_t1 v4l2loopback acpi_call

  say "2/6 Touch Bar programs, udev rules, camera unit and sleep hook"
  install_userspace "$rs"
  write_uvc_unit
  write_hook
  systemctl daemon-reload
  systemctl disable t1-trial-uvc.service 2>/dev/null
  rm -f "$OLD_UVC_UNIT"
  systemctl daemon-reload
  systemctl enable t1-uvc.service

  say "3/6 This script, and the kernel-install plugin"
  install -d "$STATE"
  install -m 0755 "$(readlink -f "$0")" "$CTL"
  write_plugin

  say "4/6 Boot entry for $(uname -r)"
  make_entry "$(uname -r)" || die "could not make the boot entry; the DKMS modules are installed but nothing else changed"
  cat "$(entry_file "$(uname -r)")"

  say "5/6 Keeping the default as it is"
  set_default "$(uname -r)"

  say "6/6 Done"
  echo "A normal boot is unchanged. Test the new entry once before making it the default:"
  echo "  sudo grub2-reboot $(entry_id "$(uname -r)")   then reboot (one boot only)"
  echo "Make it the default:  sudo t1stack-ctl default on     Put the old stack back:  sudo t1stack-ctl default off"
  echo "The webcam needs one more step as your normal user, see \"Webcam for your apps\" in README.md (it installs t1-camera.service)."
  echo "Then, as your normal user (no sudo), add the optional Touch Bar layouts app:  bash touchdeck/install.sh --examples"
}

do_default() {
  need_root
  local k; k=$(uname -r)
  case "${1:-}" in
    on)  [ -f "$(entry_file "$k")" ] || die "no Touch Bar entry for $k; run install first"
         install -d "$STATE"; : > "$FLAG"; set_default "$k"
         echo "To reach the old stack at boot: hold Esc (or Shift) while GRUB loads, or choose the normal entry in the menu." ;;
    off) rm -f "$FLAG"; set_default "$k" ;;
    *)   die "usage: default on|off" ;;
  esac
  grub2-editenv list 2>/dev/null | grep -E '^saved_entry='
}

do_status() {
  local k; k=$(uname -r)
  echo "running kernel: $k   (Touch Bar stack active: $(grep -q t1trial /proc/cmdline && echo yes || echo no))"
  dkms status -m t1stack 2>/dev/null
  echo "default entry: $(grub2-editenv list 2>/dev/null | grep '^saved_entry=')   default-on flag: $([ -f "$FLAG" ] && echo set || echo not set)"
  ls -l "$ENTRY_DIR"/t1stack-*.conf /boot/initramfs-*-t1stack.img 2>/dev/null
  systemctl is-enabled t1-uvc.service 2>/dev/null
  ls -l "$PLUGIN" "$HOOK" "$CTL" 2>&1 | cut -c1-120
}

do_update() {
  need_root
  local k=${1:-}; [ -n "$k" ] || die "usage: update <kernel-version>"
  if make_entry "$k"; then set_default "$k"
  else remove_entry "$k"; set_default "$k"; fi
}

do_uninstall() {
  need_root
  rm -f "$FLAG"
  grub2-set-default "$(normal_id "$(uname -r)")" 2>/dev/null
  rm -f "$ENTRY_DIR"/t1stack-*.conf /boot/initramfs-*-t1stack.img "$PLUGIN" "$HOOK" "$UVC_UNIT" "$LOOP_CONF"
  systemctl disable t1-uvc.service 2>/dev/null
  systemctl --global disable t1-touchbar.service 2>/dev/null
  rm -f "$UNIT_DIR/t1-touchbar-hw.service" "$UNIT_DIR/t1-touchbar-hw.socket" "$USER_UNIT" "$SBIN/t1-touchbar-hw" "$SBIN/t1-touchbar" \
        "$UDEV_FLAG" "$UDEV_MUX" "$UDEV_DRM" "$BLACKLIST_CONF" "$PROVIDER"
  rm -rf "$USER_DROPIN"
  udevadm control --reload
  systemctl daemon-reload
  dkms remove "t1stack/$VER" --all 2>/dev/null
  rm -rf "$SRC_DIR" "$STATE" "$CTL"
  depmod -a
  echo "Removed. The normal entry is the default again. The group t1bridge and $HOME-side build files are left alone."
}

case "${1:-}" in
  install)      do_install ;;
  update)       do_update "${2:-}" ;;
  remove-entry) need_root; remove_entry "${2:-x}"; set_default "$(uname -r)" ;;
  default)      do_default "${2:-}" ;;
  status)       do_status ;;
  uninstall)    do_uninstall ;;
  *) sed -n 2,12p "$0"; exit 2 ;;
esac
