# Touch Bar with graphics, webcam and sleep (optional, experimental)

This is an **optional alternative** to [touchbar-driver/](../touchbar-driver/README.md). The main setup script does not
install it. It uses the [T1Bridge](https://github.com/standardagents/t1bridge) project (MIT) instead of the old Touch
Bar driver, which gives you:

- a Touch Bar that can draw anything (an included multiplexer lets several small apps share it, with a BACK button)
- the T1 webcam, still working in this mode (through a software H.264 bridge, see below)
- the Touch Bar still wakes up after sleep

Tested on one machine, a MacBookPro14,3 with Fedora 45 and kernel 7.3.8. Nothing here has been tried on another model
or another kernel. Read the limits below before you install it.

## What you give up

- **The T1's private network port** is not wired up in this mode.
- **Touch ID** was not tried.
- The Touch Bar and the webcam are driven by the **T1 in USB configuration 2**. In that configuration the camera only
  offers H.264, so the webcam is decoded in software (about 40-45% of one core at 1280x720 while an app is using it).
  When no app is using the camera, nothing runs.
- **Kernel updates** rebuild the modules with DKMS. That has been set up but **not yet seen through a real kernel update**.
  If the build fails on a new kernel, that kernel boots the normal entry (the old driver) instead.

## How it is kept safe

- The normal boot entry for each kernel is never modified. The Touch Bar stack is a **second boot entry** with its
  own initramfs.
- `install` does **not** change your default boot entry. You test the new entry once (`grub2-reboot`), then choose
  whether to make it the default.
- To get back to the old driver: `sudo t1stack-ctl default off`, or hold Esc while GRUB loads and pick the normal entry.
- Everything can be removed with `sudo t1stack-ctl uninstall`.
- The programs and rules only act when the kernel command line contains `t1trial` (the name is historical), so
  the normal entry is not affected.

## Install

Back up first. T1Bridge's own README warns about the T1's recovery state and Apple's EFI data; read it.

1. Install the build tools:

       sudo dnf install git make gcc patch cargo kernel-devel dkms systemd-devel xz-devel

2. Build (as your normal user, not sudo; it downloads the sources and installs nothing):

       bash build.sh

   It fetches T1Bridge v0.1.12 (checked against its commit hash), v4l2loopback v0.15.4 and acpi_call v1.2.2 (checked
   against the commit I read), and applies [uvc-buffer.patch](uvc-buffer.patch).

3. Install (this does not change the default boot):

       sudo bash t1stack.sh install

4. Boot the new entry once:

       sudo grub2-reboot t1stack-$(uname -r)

   then reboot. Check the Touch Bar, the camera (a camera app should show a live picture), Wi-Fi, sound, and
   sleep with `systemctl suspend`.

   **Do not test sleep with `rtcwake -m mem`.** It writes to the kernel directly, so the sleep hooks never run, and
   Wi-Fi and the Touch Bar come back broken. Use `sudo rtcwake -m no -s 90` and then `systemctl suspend`.

5. If all of that works, make it the default:

       sudo t1stack-ctl default on

## What is installed

| What | Why |
|---|---|
| DKMS package `t1stack` | `t1_cfgsel`, `appletbdrm`, `uvcvideo_t1`, `v4l2loopback`, `acpi_call` |
| `/usr/local/sbin/t1-touchbar-hw`, `t1-touchbar`, units, udev rules | T1Bridge's display service and renderer |
| `t1-uvc.service` | loads the patched camera driver and the virtual camera |
| `/usr/lib/systemd/system-sleep/t1socw-hook` | after waking, turns the Touch Bar panel power off and on again (ACPI `ASOC.SOCW`), without which the panel stays dark ([t1bridge#68](https://github.com/standardagents/t1bridge/issues/68)) |
| `/etc/kernel/install.d/98-t1stack.install` | gives each new kernel its own Touch Bar boot entry |
| `/usr/local/sbin/t1stack-ctl` | this script, for `default on|off`, `status`, `uninstall` |

Your sleep hook from the main setup (Thunderbolt and Wi-Fi) is still needed and is unchanged.

## The camera patch

The T1's camera reports a maximum frame size of 92160 bytes, which is 0.3 byte per pixel at 640x480. The driver sizes
its buffers to that, so busy H.264 keyframes are cut short and the picture freezes for a second or more whenever
there is movement. [uvc-buffer.patch](uvc-buffer.patch) gives compressed formats a 1 MiB buffer. Reported upstream as
[t1bridge#76](https://github.com/standardagents/t1bridge/issues/76).

The patched driver is built as `uvcvideo_t1`: the kernel command line blocks the stock `uvcvideo` by name.

## Webcam for your apps

`systemd/t1-camera.service` and `t1mux/t1camera-ondemand.py` keep a virtual camera, `/dev/video10` ("FaceTime HD
Camera"), always present. When an app opens it, the real camera starts; a few seconds after the last app closes, it
stops. It needs `ffmpeg` with H.264 decoding (Fedora's `ffmpeg-free` and `openh264` packages provide it).

    mkdir -p ~/.config/systemd/user ~/t1mux
    cp t1mux/* ~/t1mux/
    cp systemd/t1-camera.service ~/.config/systemd/user/
    systemctl --user enable --now t1-camera.service

## The Touch Bar multiplexer and apps

Pick a renderer for T1Bridge by naming it in `~/.config/t1bridge/renderer`. `t1mux/t1mux.py` is one: it shows the
built-in Touch Bar when idle and lets apps take the bar and give it back. See the top of `t1mux.py` for the small
JSON protocol. Included apps: `t1mux-monitor.py` (ESC, CPU, memory, temperatures, fan, battery), `t1mux-controls.py`
(volume, mute, microphone, Wi-Fi, and per-desktop night light or do-not-disturb for GNOME and KDE), `t1mux-timer.py`,
`t1mux-clock.py`, `t1mux-demo.py`, and `t1mux-launcher.py`, which starts the others.

    ~/t1mux/t1mux.sh on      # select it and restart the Touch Bar renderer (no logout needed)
    ~/t1mux/t1mux.sh off     # back to the built-in Touch Bar

`t1mux-test.py`, `t1mux-apps-test.py` and `t1fakehw.py` test it without the hardware.

GNOME toggles in `t1mux-controls.py` were not tested on real GNOME; KDE was.

## Credits

[T1Bridge](https://github.com/standardagents/t1bridge) (MIT), [v4l2loopback](https://github.com/umlaeute/v4l2loopback)
(GPL), [acpi_call](https://github.com/nix-community/acpi_call) (GPL). The sleep fix is from the report by
mightyman007 in t1bridge#68.
