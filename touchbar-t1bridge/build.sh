#!/bin/bash
# Fetch and build everything the Touch Bar stack needs. Run as your NORMAL user (not sudo). Installs nothing.
# Output goes to $T1_WORK (default ~/t1bridge-build); t1stack.sh install then installs from there.
#
# Needs: git, make, gcc, cargo (rust 1.88 or newer), kernel-devel for the running kernel, patch,
#        systemd-devel and xz-devel (the Touch Bar programs link libsystemd, libudev and liblzma).
set -euo pipefail

WORK="${T1_WORK:-$HOME/t1bridge-build}"
HERE=$(cd "$(dirname "$0")" && pwd)
T1BRIDGE_TAG=v0.1.12
T1BRIDGE_COMMIT=81cbdf81026a16e02f0bea74735c6b029a8ffae2
LOOPBACK_TAG=v0.15.4
ACPICALL_TAG=v1.2.2
ACPICALL_COMMIT=fe9dc95a83a95e4826c1a7c809d41c2f16de40a6

die() { printf 'STOP: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" != 0 ] || die "run this as your normal user, not root"
for c in git make gcc cargo patch; do command -v "$c" >/dev/null || die "$c is not installed"; done
[ -d "/lib/modules/$(uname -r)/build" ] || die "kernel-devel for $(uname -r) is not installed"
for p in libsystemd libudev liblzma; do pkg-config --exists $p 2>/dev/null || die "$p development files missing (sudo dnf install systemd-devel xz-devel)"; done

mkdir -p "$WORK"; cd "$WORK"

echo "== t1bridge $T1BRIDGE_TAG"
if [ ! -d t1bridge/.git ]; then git clone -q --branch "$T1BRIDGE_TAG" https://github.com/standardagents/t1bridge.git t1bridge; fi
[ "$(git -C t1bridge rev-parse HEAD)" = "$T1BRIDGE_COMMIT" ] || die "t1bridge is not at the commit this build was written for ($T1BRIDGE_COMMIT)"
git -C t1bridge checkout -q -- . 2>/dev/null || true

echo "== v4l2loopback $LOOPBACK_TAG, acpi_call $ACPICALL_TAG"
[ -d v4l2loopback-src/.git ] || git clone -q --depth 1 --branch "$LOOPBACK_TAG" https://github.com/umlaeute/v4l2loopback.git v4l2loopback-src
[ -d acpi_call-src/.git ] || git clone -q --depth 1 --branch "$ACPICALL_TAG" https://github.com/nix-community/acpi_call.git acpi_call-src
[ "$(git -C acpi_call-src rev-parse HEAD)" = "$ACPICALL_COMMIT" ] || die "acpi_call is not at the reviewed commit $ACPICALL_COMMIT"

echo "== Touch Bar programs (t1-touchbar-hw, t1-touchbar)"
# The upstream workspace pulls in crates from crates.io for parts we do not need. These three crates use none,
# so build them in a trimmed workspace.
cd t1bridge
# The stock renderer polls its socket every 5 ms forever (about 200 wakeups a second, ~0.4-0.7 W on this laptop
# while the stock bar is showing). t1-idle-poll.patch makes it poll every 40 ms once the bar has been quiet for 1 s.
patch -p1 --no-backup-if-mismatch < "$HERE/t1-idle-poll.patch" >/dev/null || die "the idle-poll patch no longer applies"
cat > Cargo.toml <<'TOML'
[workspace]
resolver = "3"
members = ["crates/t1-platform","crates/t1-touchbar-hw","crates/t1-touchbar"]

[workspace.package]
edition = "2024"
license = "MIT"
rust-version = "1.88"

[workspace.lints.rust]
unsafe_code = "forbid"

[workspace.lints.clippy]
all = "warn"
pedantic = "warn"
TOML
rm -f Cargo.lock
cargo build --release -p t1-touchbar-hw --features service
cargo build --release -p t1-touchbar
cd "$WORK"

echo "== Kernel module sources (with the camera buffer patch)"
T="$WORK/t1stack-1"
rm -rf "$T"; mkdir -p "$T"/{t1-cfgsel,appletbdrm-t1,uvcvideo-t1,v4l2loopback,acpi_call}
K=$WORK/t1bridge/kernel
cp "$K"/t1-cfgsel/{Makefile,t1_cfgsel.c,t1_recovery_reset.h} "$T/t1-cfgsel/"
cp "$K"/appletbdrm-t1/{Makefile,appletbdrm.c,appletbdrm_protocol.h,appletbdrm_resume.h} "$T/appletbdrm-t1/"
cp "$K"/uvcvideo-t1/{Makefile,uvc_*.c,uvc_*.h,uvcvideo.h} "$T/uvcvideo-t1/"
# The patch is written against the t1bridge tree layout (a/kernel/uvcvideo-t1/...).
mkdir -p "$WORK/patchroot/kernel" && rm -rf "$WORK/patchroot/kernel/uvcvideo-t1" && cp -r "$T/uvcvideo-t1" "$WORK/patchroot/kernel/uvcvideo-t1"
( cd "$WORK/patchroot" && patch -p1 --no-backup-if-mismatch < "$HERE/uvc-buffer.patch" ) || die "the camera patch no longer applies"
cp "$WORK/patchroot/kernel/uvcvideo-t1/"* "$T/uvcvideo-t1/"
# Build it as uvcvideo_t1 so it can coexist with (and not be blocked like) the stock uvcvideo.
sed -i -e 's/^uvcvideo-objs /uvcvideo_t1-objs /' -e 's/obj-m += uvcvideo.o/obj-m += uvcvideo_t1.o/' "$T/uvcvideo-t1/Makefile"
grep -q 'obj-m += uvcvideo_t1.o' "$T/uvcvideo-t1/Makefile" || die "could not rename the camera module"
! grep -q '^uvcvideo-objs' "$T/uvcvideo-t1/Makefile" || die "camera Makefile rename incomplete"
L=$WORK/v4l2loopback-src
cp "$L"/{Kbuild,Makefile,v4l2loopback.c,v4l2loopback.h,v4l2loopback_formats.h,COPYING} "$T/v4l2loopback/"
cp "$WORK"/acpi_call-src/{Makefile,acpi_call.c,VERSION} "$T/acpi_call/"
cp "$HERE/dkms/Makefile" "$HERE/dkms/dkms.conf" "$T/"

echo "== Test build of the modules (not installed)"
( cd "$T" && make >/dev/null 2>"$WORK/module-build.log" ) || { tail -20 "$WORK/module-build.log"; die "module build failed"; }
for m in t1-cfgsel/t1_cfgsel appletbdrm-t1/appletbdrm uvcvideo-t1/uvcvideo_t1 v4l2loopback/v4l2loopback acpi_call/acpi_call; do
  [ -f "$T/$m.ko" ] || die "$m.ko was not built"
done
( cd "$T" && make clean >/dev/null 2>&1 ) || true
echo
echo "Built in $WORK. Next:  sudo T1_WORK=$WORK bash $HERE/t1stack.sh install"
