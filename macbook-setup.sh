#!/usr/bin/env bash
# macbook-setup.sh — Fedora setup for a 2016/2017 MacBook Pro with Touch Bar
# (tested on ONE machine: MacBookPro14,3, 15" 2017, Fedora 45, kernels 7.3.6 and 7.3.8)
#
# Sets up: internal speakers (CS8409), Touch Bar (function/media keys),
# Wi-Fi (BCM43602: 5 GHz calibration + stability), USB-C hot-plug fix, and sleep/wake fixes.
#
# Usage:  sudo bash macbook-setup.sh --country XX      (read README.md first)
#   --country XX   Two-letter Wi-Fi regulatory country (e.g. GB, US, DE). Required
#                  for full 5 GHz channel/power use.
#   --skip-audio | --skip-touchbar | --skip-wifi | --skip-suspend | --skip-usbc
#   (--skip-suspend leaves sleep settings alone; without the fixes the Mac does not wake reliably)
#
# Safe to re-run. Re-run the audio part after each kernel update (it is not
# DKMS-managed). Runs a full system upgrade and downloads third-party code as root.

set -u

COUNTRY=""
DO_AUDIO=1; DO_TB=1; DO_WIFI=1; DO_SUSPEND=1; DO_USBC=1
WORKDIR=/opt/macbook-setup
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG=/var/log/macbook-setup.log

# Third-party inputs, pinned to the versions that were tested
SND_HDA_REPO=https://github.com/davidjo/snd_hda_macbookpro.git
SND_HDA_REF="${SND_HDA_REF:-1931615d723899f64b352e9e7ed2368c21c49728}"
NVRAM_URL=https://gist.githubusercontent.com/MikeRatcliffe/9614c16a8ea09731a9d5e91685bd8c80/raw/bd7af7c6f01df3ccee1471d36cb8df15d618a6aa/brcmfmac43602-pcie.txt
NVRAM_SHA256=b109f3e6663b0e888c2559e36f7e0109f2a3a6b9765786d11f849f16d4b32d06
WIFI_MAC="${WIFI_MAC:-00:90:4c:0d:f4:3e}"   # the card's generic default address
declare -a RESULTS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --country) COUNTRY="${2:-}"; shift 2 ;;
    --skip-audio) DO_AUDIO=0; shift ;;
    --skip-touchbar) DO_TB=0; shift ;;
    --skip-wifi) DO_WIFI=0; shift ;;
    --skip-suspend) DO_SUSPEND=0; shift ;;
    --skip-usbc) DO_USBC=0; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

say()  { echo -e "\n\033[1;34m==> $*\033[0m" | tee -a "$LOG"; }
ok()   { RESULTS+=("  [OK]   $*"); }
warn() { RESULTS+=("  [WARN] $*"); }
fail() { RESULTS+=("  [FAIL] $*"); }
# Commands run with no stdin and a 30-minute limit, so a hidden prompt fails instead of hanging.
export GIT_TERMINAL_PROMPT=0
run()  {
  echo "[$(date +%T)] + $*" | tee -a "$LOG"
  timeout 1800 "$@" </dev/null >>"$LOG" 2>&1
  local rc=$?
  echo "[$(date +%T)]   exit $rc" >>"$LOG"
  return $rc
}

# ---------------------------------------------------------------- preflight
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
grep -qi fedora /etc/os-release || { echo "This script is for Fedora."; exit 1; }
: >"$LOG"
MODEL=$(cat /sys/class/dmi/id/product_name 2>/dev/null || echo unknown)
KVER=$(uname -r)
say "Model: $MODEL   Kernel: $KVER"
case "$MODEL" in
  MacBookPro13,2|MacBookPro13,3|MacBookPro14,2|MacBookPro14,3) ;;
  *) echo "Warning: expected MacBookPro13,2/13,3/14,2/14,3, got '$MODEL'."
     read -r -p "Continue anyway? [y/N] " a; [ "$a" = y ] || exit 1 ;;
esac

if [ "$DO_WIFI" -eq 1 ] && [ -z "$COUNTRY" ]; then
  read -r -p "Two-letter Wi-Fi country code (e.g. GB, US): " COUNTRY
fi
COUNTRY=$(echo "$COUNTRY" | tr '[:lower:]' '[:upper:]')

say "Bringing the system fully up to date first (drivers must be built for the kernel you will actually boot)"
if ! run dnf -y upgrade --refresh; then
  echo "System update failed — see $LOG. Fix the network/mirror problem and re-run."; exit 1
fi
# Make sure every installed kernel has an initramfs (a failed dracut run leaves an unbootable entry)
for k in $(rpm -q kernel-core --qf '%{VERSION}-%{RELEASE}.%{ARCH}\n'); do
  if [ ! -s "/boot/initramfs-$k.img" ]; then
    say "Rebuilding missing initramfs for $k"
    run dracut --force --kver "$k" || { echo "dracut failed for $k — do NOT reboot into it. See $LOG."; exit 1; }
  fi
done
LATEST=$(rpm -q kernel-core --qf '%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort -V | tail -1)
if [ "$LATEST" != "$KVER" ]; then
  echo -e "\nA newer kernel ($LATEST) is installed but you are running $KVER."
  echo "Reboot into it (sudo reboot), then run this script again."
  exit 0
fi

say "Installing build tools (needs internet: use USB tethering/ethernet if Wi-Fi is flaky)"
if run dnf -y install "kernel-devel-$KVER" kernel-headers gcc make dkms git patch wget xz tar iw pciutils usbutils; then
  ok "Build tools installed"
else
  fail "dnf install failed — see $LOG. Is the running kernel the newest installed? Reboot after 'dnf upgrade' and retry."
fi
mkdir -p "$WORKDIR"

# ---------------------------------------------------------------- audio
# Kernel 7.3 turned hda_codec.jacktbl from an array into a linked list; the
# upstream audio driver (as of Dec 2026) still uses the array. This patches it,
# version-guarded so it is a no-op on older kernels. Skipped if upstream fixed it.
write_jacktbl_fix() {
cat >"$WORKDIR/fix_jacktbl.py" <<'PYEOF'
#!/usr/bin/env python3
"""Adapt snd_hda_macbookpro's cirrus_apple.h to kernel 7.3, where
hda_codec.jacktbl changed from a struct snd_array to a linked list
(jacktbl / jacktbl_last / jacktbl_used, linked by hda_jack_tbl.next)."""
import sys

path = sys.argv[1]
src = open(path).read()
orig = src

def rep(old, new):
    global src
    n = src.count(old)
    if n != 1:
        sys.exit(f"expected 1 match, found {n}: {old[:60]!r}")
    src = src.replace(old, new)

GUARD = "#if LINUX_VERSION_CODE >= KERNEL_VERSION(7, 3, 0)"

# rename every counter read to a macro first (tag assignment, debug printks, loops)
src = src.replace("codec->jacktbl.used", "CS8409_JACKTBL_USED(codec)")

# helper macro, placed before the first function that needs it
rep("// another copied routine as this is local to hda_jack.c\nstatic struct hda_jack_tbl *\ncs8409_any_jack_tbl_get_from_nid",
    GUARD + "\n#define CS8409_JACKTBL_USED(c) ((c)->jacktbl_used)\n#else\n"
    "#define CS8409_JACKTBL_USED(c) ((c)->jacktbl.used)\n#endif\n\n"
    "// another copied routine as this is local to hda_jack.c\nstatic struct hda_jack_tbl *\ncs8409_any_jack_tbl_get_from_nid")

# 1. lookup by nid
rep("""        struct hda_jack_tbl *jack = codec->jacktbl.list;
        int i;

        if (!nid || !jack)
                return NULL;
        for (i = 0; i < CS8409_JACKTBL_USED(codec); i++, jack++)
                if (jack->nid == nid)
                        return jack;
        return NULL;""",
GUARD + """
        struct hda_jack_tbl *jack;

        if (!nid)
                return NULL;
        for (jack = codec->jacktbl; jack; jack = jack->next)
                if (jack->nid == nid)
                        return jack;
        return NULL;
#else
        struct hda_jack_tbl *jack = codec->jacktbl.list;
        int i;

        if (!nid || !jack)
                return NULL;
        for (i = 0; i < CS8409_JACKTBL_USED(codec); i++, jack++)
                if (jack->nid == nid)
                        return jack;
        return NULL;
#endif""")

# 2. allocate a new entry (mirrors snd_hda_jack_tbl_new in 7.3 sound/hda/common/jack.c)
rep("""        jack = snd_array_new(&codec->jacktbl);
        if (!jack)
                return NULL;""",
GUARD + """
        jack = kzalloc(sizeof(*jack), GFP_KERNEL);
        if (!jack)
                return NULL;
        if (!codec->jacktbl)
                codec->jacktbl = jack;
        else
                codec->jacktbl_last->next = jack;
        codec->jacktbl_last = jack;
        codec->jacktbl_used++;
#else
        jack = snd_array_new(&codec->jacktbl);
        if (!jack)
                return NULL;
#endif""")

# 3. debug dump loop
rep("""        struct hda_jack_tbl *jack = codec->jacktbl.list;
        int i;
        struct hda_jack_callback *cb;

        for (i = 0; i < CS8409_JACKTBL_USED(codec); i++, jack++) {""",
GUARD + """
        struct hda_jack_tbl *jack;
        int i;
        struct hda_jack_callback *cb;

        for (i = 0, jack = codec->jacktbl; jack; i++, jack = jack->next) {
#else
        struct hda_jack_tbl *jack = codec->jacktbl.list;
        int i;
        struct hda_jack_callback *cb;

        for (i = 0; i < CS8409_JACKTBL_USED(codec); i++, jack++) {
#endif""")


if src == orig:
    sys.exit("no changes made")
open(path, "w").write(src)
print("patched", path)
PYEOF
}

setup_audio() {
  say "Audio: Cirrus CS8409 speaker driver (davidjo/snd_hda_macbookpro)"
  local d="$WORKDIR/snd_hda_macbookpro"
  local f="$d/patch_cirrus/cirrus_apple.h"
  if [ ! -d "$d/.git" ]; then run git clone "$SND_HDA_REPO" "$d"; fi
  [ -f "$f" ] || { fail "Audio: could not clone driver repo"; return; }
  run git -C "$d" checkout -- patch_cirrus/cirrus_apple.h   # drop our earlier patch
  run git -C "$d" fetch origin
  if ! run git -C "$d" checkout --detach "$SND_HDA_REF"; then
    fail "Audio: could not check out $SND_HDA_REF of the driver repo"; return
  fi

  if grep -q 'codec->jacktbl\.list' "$f"; then
    write_jacktbl_fix
    if run python3 "$WORKDIR/fix_jacktbl.py" "$f"; then
      ok "Audio: applied kernel 7.3+ jack-table fix to the driver source"
    else
      warn "Audio: kernel 7.3 fix did not apply (upstream code changed?) — build may fail"
    fi
  fi

  # Without this, sound stays silent after sleep: the driver has no wake-up code of its own.
  if run python3 -I "$SCRIPT_DIR/sleep/audio-wake-patch.py" "$f"; then
    ok "Audio: applied the sound-after-sleep fix to the driver source"
  else
    warn "Audio: sound-after-sleep fix did not apply — expect no sound after waking until a reboot"
  fi

  # Note: 'SSL error ... signing_key.pem' in the log is harmless — the module is
  # installed unsigned, which is fine because these Macs don't use Secure Boot.
  if (cd "$d" && run bash ./install.cirrus.driver.sh) && modinfo -n snd-hda-codec-cs8409 2>/dev/null | grep -q '/updates/'; then
    ok "Audio: driver installed for $KVER. Reboot to activate."
    warn "Audio: re-run 'sudo bash macbook-setup.sh --skip-touchbar --skip-wifi --skip-suspend --skip-usbc' after each kernel update (Fedora updates kernels often)"
  else
    fail "Audio: driver build/install failed — see $LOG and the repo README ($d)"
  fi
}

# ---------------------------------------------------------------- touch bar
setup_touchbar() {
  say "Touch Bar (T1 iBridge, USB 05ac:8600)"
  if ! lsusb 2>/dev/null | grep -qi '05ac:8600'; then
    warn "Touch Bar: iBridge USB device 05ac:8600 not found — skipping"; return
  fi
  # Fedora's kernel has the mainline T1/T2 Touch Bar drivers switched off and the old
  # out-of-tree driver no longer compiles on 7.x, so use the bundled port (./touchbar-driver).
  local pkg="$SCRIPT_DIR/touchbar-driver"
  if [ ! -x "$pkg/install.sh" ] && [ -f "$pkg/install.sh" ]; then chmod +x "$pkg/install.sh"; fi
  if [ ! -f "$pkg/install.sh" ]; then
    fail "Touch Bar: bundled driver folder not found at $pkg (keep 'touchbar-driver/' next to this script)"; return
  fi
  if run bash "$pkg/install.sh"; then
    ok "Touch Bar: driver installed (DKMS, rebuilds on kernel updates) + boot handover service. Esc/F-keys/media keys appear after it starts."
  else
    fail "Touch Bar: driver install failed — see $LOG"
  fi
}

# ---------------------------------------------------------------- wifi
setup_wifi() {
  say "Wi-Fi: Broadcom BCM43602 (brcmfmac)"
  if ! lspci -nn | grep -qi '14e4:43ba'; then
    warn "Wi-Fi: BCM43602 (14e4:43ba) not found — skipping"; return
  fi
  # 0. Calibration file: without it the card only offered 2.4 GHz at a very weak signal.
  #    Community-made, not an official Apple file and not shipped in this repo: it is
  #    downloaded from a pinned revision and checked. Takes effect after a reboot.
  local nv="$WORKDIR/brcmfmac43602-pcie.txt" dest=/lib/firmware/brcm/brcmfmac43602-pcie.txt
  if [ -e "$dest" ]; then
    ok "Wi-Fi: $dest already exists, left as it is"
  elif run wget -O "$nv" "$NVRAM_URL" && echo "$NVRAM_SHA256  $nv" | sha256sum -c --status; then
    sed -i -e 's/\r$//' -e "s/^macaddr=.*/macaddr=$WIFI_MAC/" "$nv"
    install -m 644 "$nv" "$dest"
    ok "Wi-Fi: calibration file installed (enables 5 GHz after reboot)"
  else
    warn "Wi-Fi: could not download or verify the calibration file; card may stay 2.4 GHz only"
  fi
  # 1. Power saving causes the drops and slowdowns
  mkdir -p /etc/NetworkManager/conf.d
  printf '[connection]\nwifi.powersave = 2\n' >/etc/NetworkManager/conf.d/99-wifi-powersave-off.conf
  ok "Wi-Fi: NetworkManager power saving disabled"

  # 2. Regulatory domain — without it you get the restrictive 'world' domain
  if [[ "$COUNTRY" =~ ^[A-Z]{2}$ ]]; then
    echo "options cfg80211 ieee80211_regdom=$COUNTRY" >/etc/modprobe.d/cfg80211-regdom.conf
    run iw reg set "$COUNTRY"
    ok "Wi-Fi: regulatory domain set to $COUNTRY"
  else
    warn "Wi-Fi: no valid country code given; regulatory domain not set"
  fi

  # 3. brcmfmac: disable firmware features that break WPA3/SAE and cause reconnect loops
  echo 'options brcmfmac feature_disable=0x82000' >/etc/modprobe.d/brcmfmac.conf
  ok "Wi-Fi: brcmfmac SAE/WPA3 offload disabled (fixes common connection failures)"
  # Keep the Wi-Fi driver out of the initramfs: loaded there without its helper module, the card's firmware
  # crashes and there is no Wi-Fi until the next boot (seen after DKMS rebuilt the initramfs).
  install -d /etc/dracut.conf.d
  echo 'omit_drivers+=" brcmfmac brcmfmac_wcc brcmutil "' >/etc/dracut.conf.d/50-macbook-brcmfmac.conf
  run systemctl restart NetworkManager
}

# ---------------------------------------------------------------- sleep
setup_suspend() {
  say "Sleep: fixes needed for the Mac to wake up again"
  local hook="$SCRIPT_DIR/sleep/macbook-sleep-hook"
  if [ ! -f "$hook" ]; then
    fail "Sleep: $hook not found (keep the 'sleep/' folder next to this script)"; return
  fi
  [ "$MODEL" = MacBookPro14,3 ] || warn "Sleep: only tested on MacBookPro14,3"

  # 1. Keep the SSD out of D3cold
  cat >/usr/local/sbin/macbook-nvme-d3cold.sh <<'NVME'
#!/bin/sh
# Every device the nvme driver runs: Apple's own SSD (S3X, on the 13") does not report the NVMe class code.
for dev in /sys/bus/pci/drivers/nvme/0000:*; do
  [ -w "$dev/d3cold_allowed" ] && echo 0 > "$dev/d3cold_allowed"
done
exit 0
NVME
  chmod +x /usr/local/sbin/macbook-nvme-d3cold.sh
  cat >/etc/systemd/system/macbook-nvme-d3cold.service <<'UNIT'
[Unit]
Description=Disable NVMe D3cold on MacBook Pro (suspend fix)
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/macbook-nvme-d3cold.sh
[Install]
WantedBy=multi-user.target
UNIT
  run systemctl daemon-reload
  run systemctl enable --now macbook-nvme-d3cold.service || { fail "Sleep: could not enable the SSD service — see $LOG"; return; }

  # 2. Thunderbolt and Wi-Fi handling around each sleep
  install -D -m 755 "$hook" /usr/lib/systemd/system-sleep/macbook-sleep-hook \
    || { fail "Sleep: could not install the sleep hook"; return; }
  sed -i 's/\r$//' /usr/lib/systemd/system-sleep/macbook-sleep-hook

  # 3. Allow suspend (an earlier version of this script turned it off). Hibernate is untested: keep it off.
  rm -f /etc/systemd/logind.conf.d/99-macbook-no-sleep.conf
  run systemctl unmask sleep.target suspend.target
  run systemctl mask hibernate.target hybrid-sleep.target suspend-then-hibernate.target
  ok "Sleep: fixes installed. Reboot, then test by closing the lid after saving your work"
}

# ---------------------------------------------------------------- usb-c hot-plug
setup_usbc() {
  say "USB-C: keep the Thunderbolt USB controllers awake (hot-plug fix)"
  # Firmware does not give the OS PME control, so these controllers (8086:15d4) never wake from
  # runtime suspend when something is plugged in. Keeping them on fixes hot-plugging.
  printf 'ACTION=="add|bind", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x15d4", ATTR{power/control}="on"
' >/etc/udev/rules.d/99-thunderbolt-usb-awake.rules
  run udevadm control --reload
  run udevadm trigger --subsystem-match=pci
  ok "USB-C: hot-plug fix installed (udev rule keeps Thunderbolt USB controllers awake)"
}

[ "$DO_AUDIO" -eq 1 ]   && setup_audio
[ "$DO_TB" -eq 1 ]      && setup_touchbar
[ "$DO_WIFI" -eq 1 ]    && setup_wifi
[ "$DO_SUSPEND" -eq 1 ] && setup_suspend
[ "$DO_USBC" -eq 1 ]    && setup_usbc

say "Summary (full log: $LOG)"
printf '%s\n' "${RESULTS[@]}" | tee -a "$LOG"
echo -e "\nReboot now to activate everything: sudo reboot"
