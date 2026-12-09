#!/usr/bin/env bash
# Optional: 80 MHz Wi-Fi on the BCM43602.
#
# With the stock driver the card is limited to 40 MHz, because Linux sends it a country
# setting that has no 80 MHz channels. This builds a copy of the kernel's own brcmfmac driver
# with one change: it no longer sends the card a country (Linux still applies its own limits
# for your country). The card then uses the country and revision in its calibration file.
#
#   sudo bash wifi/macbook-wifi-80mhz.sh install [--country XX] [--regrev N]
#   sudo bash wifi/macbook-wifi-80mhz.sh remove
#        bash wifi/macbook-wifi-80mhz.sh status
#        bash wifi/macbook-wifi-80mhz.sh build      (test the build only; installs nothing)
#
# Tested only with --country GB, revision 3, on one MacBookPro14,3. For any other country find
# a revision by trial, and check with "status" that 80 MHz channels appear.
#
# Run "install" again after every kernel update. Until then the new kernel simply uses
# Fedora's own driver (Wi-Fi works, at 40 MHz).
set -euo pipefail

nvram=/lib/firmware/brcm/brcmfmac43602-pcie.txt
backup=$nvram.before-80mhz
cached_source=/opt/macbook-setup/snd_hda_macbookpro/build
kver=$(uname -r)
base=${kver%%-*}
base=${base%.0}                      # kernel.org names 7.4.0 as 7.4
series=${base%%.*}.x

work=""
die() { echo "Error: $*" >&2; [ -z "$work" ] || rm -rf "$work"; exit 1; }
need_root() { [ "$EUID" = 0 ] || die "run this with sudo."; }

ours() { grep -aq 'fixed_regdom' "$1" 2>/dev/null; }

find_source() {  # prints the path of the kernel source tarball
    local tar=$cached_source/linux-$base.tar.xz
    if [ -f "$tar" ]; then echo "$tar"; return; fi
    local dir=${TMPDIR:-/tmp}/macbook-wifi-source
    mkdir -p "$dir"
    tar=$dir/linux-$base.tar.xz
    if [ ! -f "$tar" ]; then
        echo "Downloading linux-$base.tar.xz from kernel.org (about 150 MB)..." >&2
        curl -fL --retry 3 -o "$tar.part" "https://cdn.kernel.org/pub/linux/kernel/$series/linux-$base.tar.xz" >&2
        curl -fsSL "https://cdn.kernel.org/pub/linux/kernel/$series/sha256sums.asc" -o "$dir/sums" >&2
        local want got
        want=$(awk -v f="linux-$base.tar.xz" '$2 == f {print $1}' "$dir/sums")
        got=$(sha256sum "$tar.part" | cut -d' ' -f1)
        [ -n "$want" ] && [ "$want" = "$got" ] || { rm -f "$tar.part"; die "the download did not match kernel.org's checksum."; }
        mv "$tar.part" "$tar"
    fi
    echo "$tar"
}

build() {  # build [DIR]: leaves DIR/brcmfmac.ko
    local out=${1:-$(mktemp -d)}
    [ -d "/lib/modules/$kver/build" ] || die "kernel headers for $kver are missing (sudo dnf install kernel-devel)."
    command -v make gcc >/dev/null || die "make and gcc are needed."
    local src
    src=$(find_source)
    work=$(mktemp -d)
    tar -xJf "$src" -C "$work" --strip-components=6 linux-$base/drivers/net/wireless/broadcom/brcm80211
    local dir=$work/brcmfmac
    python3 -I - "$dir/cfg80211.c" <<'EOF'
import sys
path = sys.argv[1]
text = open(path).read()
head = "static void brcmf_cfg80211_reg_notifier("
if text.count(head) != 1 or "fixed_regdom" in text:
    sys.exit("This kernel's driver source is not what the patch expects.")
text = text.replace(head, '''static bool brcmf_fixed_regdom = true;
module_param_named(fixed_regdom, brcmf_fixed_regdom, bool, 0444);
MODULE_PARM_DESC(fixed_regdom,
		 "Keep the country from the NVRAM file; never send the card another one (default on)");

''' + head)
start = text.index(head)
marker = '\t/* The country code gets set to "00" by default at boot, ignore */'
at = text.index(marker, start)
if at - start > 600:
    sys.exit("This kernel's driver source is not what the patch expects.")
text = text[:at] + "\tif (brcmf_fixed_regdom)\n\t\treturn;\n\n" + text[at:]
open(path, "w").write(text)
EOF
    echo "Building the driver (about a minute)..."
    make -s -C "/lib/modules/$kver/build" M="$dir" modules >"$work/build.log" 2>&1 || { tail -20 "$work/build.log"; die "the build failed."; }

    # Safety checks against Fedora's own driver: only the new option may differ.
    local stock="$work/stock.ko"
    xz -dc "$(modinfo -k "$kver" -F filename brcmfmac)" > "$stock" 2>/dev/null || cp "$(modinfo -k "$kver" -F filename brcmfmac)" "$stock"
    [ "$(modinfo -F vermagic "$dir/brcmfmac.ko")" = "$(modinfo -F vermagic "$stock")" ] || die "built for a different kernel build than Fedora's driver."
    [ "$(modinfo -F depends "$dir/brcmfmac.ko")" = "$(modinfo -F depends "$stock")" ] || die "dependencies differ from Fedora's driver."
    diff <(nm "$stock" | awk '/__ksymtab_/ {print $NF}' | sort) <(nm "$dir/brcmfmac.ko" | awk '/__ksymtab_/ {print $NF}' | sort) >/dev/null \
        || die "exported functions differ from Fedora's driver."
    [ "$(diff <(modinfo -F parm "$stock" | cut -d: -f1 | sort) <(modinfo -F parm "$dir/brcmfmac.ko" | cut -d: -f1 | sort) | grep -c '^[<>]')" = 1 ] \
        || die "options differ from Fedora's driver in more than the new one."
    mkdir -p "$out"
    cp "$dir/brcmfmac.ko" "$out/brcmfmac.ko"
    rm -rf "$work"
    work=""
    echo "Built $out/brcmfmac.ko"
}

status() {
    echo "Kernel: $kver"
    local found=0 f
    for f in /lib/modules/*/updates/brcmfmac.ko; do
        [ -e "$f" ] && ours "$f" && { echo "Patched driver installed for: $(echo "$f" | cut -d/ -f4)"; found=1; }
    done
    [ $found = 1 ] || echo "Patched driver: not installed"
    if [ -e /sys/module/brcmfmac/parameters/fixed_regdom ]; then
        echo "Running driver: patched (fixed_regdom=$(cat /sys/module/brcmfmac/parameters/fixed_regdom))"
    else
        echo "Running driver: Fedora's own"
    fi
    grep -E '^(ccode|regrev)=' "$nvram" | tr '\n' ' '; echo
    local d phy
    for d in /sys/class/net/*; do
        [ "$(basename "$(readlink -f "$d/device/driver")" 2>/dev/null)" = brcmfmac ] || continue
        phy=$(cat "$d/phy80211/name")
        iw phy "$phy" channels | awk '
            /^[[:space:]]*\* [0-9.]+ MHz/ { off = /disabled/; if (!off) n++ }
            /VHT80/ && !off { w++ }
            END { printf "Channels offered: %d, with 80 MHz: %d\n", n, w }'
        iw dev "$(basename "$d")" info | grep channel || true
    done
}

install_all() {
    need_root
    local country regrev=""
    country=$(sed -n 's/.*ieee80211_regdom=\([A-Z][A-Z]\).*/\1/p' /etc/modprobe.d/cfg80211-regdom.conf 2>/dev/null || true)
    while [ $# -gt 0 ]; do
        case "$1" in
            --country) country=${2:-}; shift 2 ;;
            --regrev) regrev=${2:-}; shift 2 ;;
            *) die "unknown option $1" ;;
        esac
    done
    [[ "$country" =~ ^[A-Z][A-Z]$ ]] || die "give your country with --country XX (two letters)."
    if [ -z "$regrev" ]; then
        [ "$country" = GB ] && regrev=3 || die "only GB has a tested revision (3). For $country give --regrev N and check the result."
    fi
    [[ "$regrev" =~ ^[0-9]+$ ]] || die "--regrev must be a number."
    local pci
    pci=$(lspci -nn)   # read it all first: "grep -q" would stop lspci early and fail under pipefail
    [[ $pci == *14e4:43ba* ]] || die "no BCM43602 Wi-Fi card found."
    [ -f "$nvram" ] || die "$nvram is missing: run the main setup script first."

    local tmp
    tmp=$(mktemp -d)
    build "$tmp"

    [ -f "$backup" ] || cp -p "$nvram" "$backup"
    install -D -m 644 "$tmp/brcmfmac.ko" "/lib/modules/$kver/updates/brcmfmac.ko"
    sed -e "s/^ccode=.*/ccode=$country/" -e "s/^regrev=.*/regrev=$regrev/" "$backup" > "$nvram.new"
    install -m 644 "$nvram.new" "$nvram"
    rm -rf "$tmp" "$nvram.new"
    depmod -a "$kver"
    echo
    echo "Installed for kernel $kver, country $country, revision $regrev. Reboot, then run: bash $0 status"
    echo "A good result shows the patched driver running and channels with 80 MHz."
}

remove_all() {
    need_root
    local f
    for f in /lib/modules/*/updates/brcmfmac.ko; do
        if [ -e "$f" ] && ours "$f"; then
            rm -f "$f"
            rmdir --ignore-fail-on-non-empty "$(dirname "$f")" 2>/dev/null || true
        fi
    done
    if [ -f "$backup" ]; then
        install -m 644 "$backup" "$nvram"
        rm -f "$backup"
    fi
    depmod -a
    echo "Removed. Reboot to go back to Fedora's driver and the original Wi-Fi file."
}

case "${1:-}" in
    install) shift; install_all "$@" ;;
    remove) remove_all ;;
    status) status ;;
    build) build "${2:-}" ;;
    *) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
