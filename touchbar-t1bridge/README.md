# Touch Bar with graphics, webcam and sleep (optional, experimental)

This is an **optional alternative** to [touchbar-driver/](../touchbar-driver/README.md). The main setup script does not
install it. It uses the [T1Bridge](https://github.com/standardagents/t1bridge) project (MIT) instead of the old Touch
Bar driver, which gives you:

- a Touch Bar that can draw anything (an included multiplexer lets several small apps share it, with a BACK button)
- the T1 webcam, still working in this mode (through a software H.264 bridge, see below)
- volume, mute and media keys on the built-in bar, through [t1-desktop-provider](t1-desktop-provider) (T1Bridge
  leaves these to a "desktop provider" and does not ship one)
- the Touch Bar still wakes up after sleep

Developed on a MacBookPro14,3 with Fedora 45 and kernel 7.3.8. It has also been installed on a 13" MacBookPro14,2,
where the bar, the volume controls, the webcam and a short sleep work. No 2016 model
or other kernel has been tried. Read the limits below before you install it.

## What you give up

- **The T1's private network port** is not wired up in this mode.
- **Touch ID** was not tried.
- The Touch Bar and the webcam are driven by the **T1 in USB configuration 2**. In that configuration the camera only
  offers H.264, so the webcam is decoded in software (about 40-45% of one core at 1280x720 while an app is using it).
  When no app is using the camera, nothing runs.
- **Kernel updates** rebuild the modules with DKMS and give the new kernel its own Touch Bar boot entry, which becomes
  the default if the old one was. This has been seen through one real update (7.3.8 to 7.3.11, on the `14,3`).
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
   against the commit I read), and applies [uvc-buffer.patch](uvc-buffer.patch) to the camera driver and
   [t1-idle-poll.patch](t1-idle-poll.patch) to the stock Touch Bar renderer. The stock renderer checks its socket
   every 5 ms even when nothing is happening; the patch makes it check every 40 ms once the bar has been quiet for a
   second. On a MacBookPro14,3 that cut its wakeups from about 190 to 25 a second and about 0.4 W from the idle
   battery draw while the stock bar is showing (a TouchDeck layout never ran the stock renderer).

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
    cp -r t1mux/* ~/t1mux/
    cp systemd/t1-camera.service ~/.config/systemd/user/
    systemctl --user enable --now t1-camera.service
    systemctl --user restart wireplumber.service      # so apps see the new camera without logging out

## The Touch Bar multiplexer and apps

Pick a renderer for T1Bridge by naming it in `~/.config/t1bridge/renderer`. `t1mux/t1mux.py` is one: it shows the
built-in Touch Bar when idle and lets apps take the bar and give it back. See the top of `t1mux.py` for the small
JSON protocol. Included apps: `t1mux-monitor.py` (ESC, CPU, memory, temperatures, fan, battery), `t1mux-controls.py`
(volume, mute, microphone, Wi-Fi, and per-desktop night light or do-not-disturb for GNOME and KDE), `t1mux-timer.py`,
`t1mux-clock.py`, `t1mux-demo.py`, and `t1mux-launcher.py`, which starts the others.

    ~/t1mux/t1mux.sh on      # select it and restart the Touch Bar renderer (no logout needed)
    ~/t1mux/t1mux.sh off     # back to the built-in Touch Bar

`t1mux-test.py`, `t1mux-apps-test.py` and `t1fakehw.py` test it without the hardware.

**Canvas apps** draw their own pixels (graphs, tickers, animation) instead of using widgets. The app draws into shared
memory and only small "frame ready" and "free" messages cross the socket; BACK stays under `t1mux`'s control. In Python
use `TouchbarClient.acquire_canvas()` (see `t1mux_client.py`); the protocol, for other languages, is at the top of
`t1mux.py`.

The canvas apps are in [t1mux/apps](t1mux/apps/README.md), with a guide to writing your own. `t1mux-touch.py` is the
small one to copy: it draws your touches and a counter. `t1mux-stocks.py` is a demo with **made-up** share prices and headlines (needs `python3-cairo` and
`python3-gobject`):

    python3 ~/t1mux/apps/t1mux-stocks.py

`t1mux-system.py` graphs processor load, memory, swap, temperature and network traffic, and shows disk space. To open either from a TouchDeck
layout, give a button an `app` command. The app takes the whole bar, BACK returns to the buttons, and TouchDeck closes
the app when you switch to another window:

    {"type": "button", "text": "SYSTEM", "app": ["python3", "~/t1mux/apps/t1mux-system.py"]}

In the layout editor, choose "Open a Touch Bar app" under "When tapped", then type the command or pick the program
with "Choose…".

Measured on a `14,3` at 30 frames a second: the demo used about 2.5% of one CPU core, `t1mux` 5% and T1Bridge's hardware
service 11% (60 frames a second: 4.5%, 10% and 20%). The effect on battery life has not been measured.

GNOME toggles in `t1mux-controls.py` were not tested on real GNOME; KDE was.

## Credits

[T1Bridge](https://github.com/standardagents/t1bridge) (MIT), [v4l2loopback](https://github.com/umlaeute/v4l2loopback)
(GPL), [acpi_call](https://github.com/nix-community/acpi_call) (GPL). The sleep fix is from the report by
mightyman007 in t1bridge#68.

## TouchDeck: a Touch Bar layout for each app (experimental)

Most apps know nothing about the Touch Bar. TouchDeck follows which window has focus. If that app has a layout file, TouchDeck
shows it on the Touch Bar; for every other app it lets go, so the normal controls come back. Tap BACK to hide a layout
for the window you are in; it returns when you switch back to the app.

Plasma only for now: the focus feed is a small KWin script that TouchDeck loads itself. Needs t1mux selected
(`~/t1mux/t1mux.sh on`), `python3-dbus` and `python3-gobject`.

    bash touchdeck/install.sh --examples

Run it as your normal user (no sudo). It copies t1mux and TouchDeck to `~/t1mux`, selects t1mux as the Touch Bar
renderer (the Touch Bar restarts for a moment), adds *TouchDeck Layouts* to the application menu, starts the service and
makes it start at every login, and checks for what it needs. `--examples` also copies the example layouts, never over a
file of yours; leave it off to start empty. Run it again after pulling updates. `bash touchdeck/uninstall.sh` removes
it again and keeps your layouts and theme (add `--purge` to delete those too). By hand, the same steps are:

    cp -r t1mux/*.py t1mux/t1mux.sh t1mux/apps ~/t1mux/
    cp touchdeck/*.py touchdeck/touchdeck-focus.js touchdeck/touchdeck-set ~/t1mux/
    ~/t1mux/t1mux.sh on
    mkdir -p ~/.config/touchdeck/layouts ~/.config/systemd/user
    cp touchdeck/touchdeck.service ~/.config/systemd/user/
    systemctl --user enable --now touchdeck.service

### Starting and stopping TouchDeck

TouchDeck runs as a user service. `enable --now` above starts it and makes it start at every login.

    systemctl --user status touchdeck.service      # is it running? (also shows its latest messages)
    systemctl --user stop touchdeck.service        # stop it now: the normal Touch Bar controls come straight back
    systemctl --user start touchdeck.service       # start it again
    systemctl --user restart touchdeck.service     # after updating its files
    systemctl --user disable --now touchdeck.service   # stop it and do not start it at login
    journalctl --user -u touchdeck.service -e      # its log: layouts that were skipped and why, t1mux problems

Stopping TouchDeck only stops the layouts; your layout files, theme and the editor are untouched, and t1mux keeps running.
To go back to the stock Touch Bar completely, also run `~/t1mux/t1mux.sh off`. Layout and theme files are re-read within
a couple of seconds of saving, so you rarely need to restart it. To remove TouchDeck, run `bash touchdeck/uninstall.sh` (see above).  By hand: disable it as above and delete
`~/.config/systemd/user/touchdeck.service`, `~/.config/touchdeck` and its files in `~/t1mux`.

Then make layouts without editing files by hand:

    python3 ~/t1mux/touchdeck-edit.py

(The installer adds the menu entry; by hand, copy `touchdeck/touchdeck-edit.desktop` to `~/.local/share/applications/` and replace `HOME_PLACEHOLDER` with your home folder.)

The editor needs GTK 4 (`python3-gobject`). Choose **New app layout…**, then click the window of the app you want; add buttons, sliders, keys and labels, give them text, colours and icons, and watch the preview. Changes are saved as you make them and TouchDeck shows them within a couple of seconds. **Pick window…** re-targets a layout to a different app. The window picker is KDE Plasma's; on other desktops type the window class into the App box.

A layout is one JSON file in `~/.config/touchdeck/layouts/`, picked up within a couple of seconds of saving. The format
is described at the top of [touchdeck_core.py](touchdeck/touchdeck_core.py). Buttons run a command, open a row of
more buttons, or (for Esc and F1 to F12) tap the key; sliders run a command with their value. To find the class name of
a window, focus it and run:

    busctl --user call org.touchdeck.Daemon /org/touchdeck/Daemon org.touchdeck.Daemon Status

Buttons, keys and labels can have an `"icon"`: a theme icon name such as `media-playback-start`, or the path of any image.
Icons need `python3-gobject`; without it buttons show their text only. A layout that matches `"desktop"` is shown when no
app window has focus (you clicked the desktop or a panel), which suits a row of quick-launch buttons; see
`examples/desktop.json`. It replaces the normal Touch Bar controls while it is showing, so add what you still want.

### Example layouts

[touchdeck/examples](touchdeck/examples) has ready-made layouts to copy into `~/.config/touchdeck/layouts/` and change in
the editor: `desktop` (quick-launch row), `konsole`, `vlc`, `monitor` (CPU, memory, network, volume and brightness),
`firefox` (reload, find, full screen, developer tools, a track scrubber and volume), `dolphin` (rename, split, terminal
panel, refresh, new windows), `impress` (LibreOffice slide show), `spotify` (previous, play, next, scrubber, volume) and
`controls` (volume, microphone, screen and keyboard brightness, battery, for System Settings). Keys such as F5 are real
key taps, so they do whatever the app does with that key. Check what a window is called with the `Status` command above.

### Theme: font, rounded corners, default colours

**Theme: font, corners, colours…** in the editor changes the look of every layout at once, and you see it on the Touch
Bar as you drag. It is saved in `~/.config/touchdeck/theme.json` (next to the `layouts` folder), which you can also edit
by hand; see [touchdeck_theme.py](touchdeck/touchdeck_theme.py) for every setting:

    {"font": "Cantarell", "font_size": 26, "bold": true, "radius": 14,
     "colors": {"button": "#2a3a5a", "bar_fill": "#e07020"}, "palette": {"blue": "#3050e0"}}

- **Font:** any installed font family, or `pixel` for the built-in blocky font (the default). System fonts are drawn by
  TouchDeck into small images that t1mux paints, so they need `python3-gobject` with Pango and `pycairo`. Without them the
  pixel font is used. Text in a system font can use lower case and non-Latin characters; sliders then show their text
  without the number. The BACK button follows the whole theme: font, rounding and its own two colours.
- **Rounded corners:** 0 (square) to 30 pixels. Edges are not anti-aliased.
- **Colours:** `colors` sets the defaults for widgets with no colour of their own (button, outline, bar fill, bar empty
  part, text, label text, pressed button and its text, background, BACK button and its text). `palette` changes what the named colours (`blue`,
  `red`, …) look like.

### Bars, sliders and labels fed by live numbers

While the editor is open, the layout you are working on is also shown on the real Touch Bar and follows your edits (taps
on it do nothing; it is a preview). A bar, slider or label can take its number from a `"source"`, chosen in the editor under **Shows**:

| Source | Shows |
| --- | --- |
| `cpu`, `memory`, `swap`, `battery` | percentages |
| `cpu_temp`, `gpu_temp`, `fan` | temperatures (30 to 100 °C fills the bar) and fan speed |
| `net_down`, `net_up` | network speed (fills at 100 Mbit/s) |
| `volume`, `mic`, `brightness`, `kbd_backlight`, `media_position` | a slider on these **sets** them: volume and mic through `wpctl`, brightness through logind (no root needed), the playing track's position through MPRIS (VLC, Firefox, Spotify and so on) |
| `{"command": "…"}` | any command that prints a number, run about once a second |
| `{"file": "…"}` | a file holding a number |
| `{"push": "name"}` | a number any program gives it |

Add `"min"` and `"max"` to say which raw numbers are empty and full (default 0 to 100), and `"interval"` for how often
(seconds). Use `{value}` (the percentage) and `{raw}` (the number with its unit) in the text:

    {"type": "bar", "text": "KEYS {raw}/s", "source": {"push": "keys", "max": 15}}

To feed that from your own program, for example a keys-per-second counter, have it run `touchdeck-set keys 7` whenever the
number changes (see [touchdeck-set](touchdeck/touchdeck-set); it needs `busctl`). Or skip the program-to-daemon step and
point `"command"` or `"file"` at wherever the program already writes its number. A slider whose source cannot be set (a
command, say) still needs a `"run"` command to do anything; `{value}` in it is the handle position. See
`examples/monitor.json`. The editor's preview shows the middle value for command, file and push sources so that it never
runs what you are still typing.

Not done yet: other keyboard shortcuts as button actions (the
Touch Bar can only send Esc and F1 to F12 itself; anything else needs a separate virtual keyboard). GNOME has no
focus feed yet. `python3 touchdeck/touchdeck-test.py` tests it without the hardware.
