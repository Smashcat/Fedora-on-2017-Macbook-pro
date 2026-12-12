# Diagnostics

Read-only scripts that collect what is useful when something on the Mac misbehaves, so the answer is in a file
instead of in your head. None of them changes the system or prints passwords. Output goes to `~/diag/out`.

| Script | What it does |
|---|---|
| `diag` | Full report to `~/diag/out/diag-HOST-DATE.txt` plus a short summary on screen. |
| `diag summary` | About 10 lines: kernel, Wi-Fi state and association rejects, sleeps this boot, battery, boot GPU, Touch Bar USB id and services, error count. Easy to paste into an issue. |
| `diag wifi`, `sleep`, `power`, `gpu`, `touchbar`, `errors`, `system` | One section on screen. Some details (the Radeon's power state) need `sudo`. |
| `diag usb` | Copy the newest reports to a mounted USB stick, into a `diag` folder. |
| `wifi-recover reload` / `reset` / `remove` | Run with `sudo`. Unload the Broadcom driver, optionally PCI-reset the card or remove and rescan it, load it again and report whether Wi-Fi came back. The only script that changes anything, and only the Wi-Fi driver. |
| `wake-watch` | Saves a `diag` snapshot 20 s and 90 s after every wake from sleep (the newest 40 are kept), so the state at wake is recorded even if you restart before looking. |

## Install

    mkdir -p ~/diag/out ~/.local/bin ~/.config/systemd/user
    cp diag/diag diag/wifi-recover diag/wake-watch ~/diag/
    cp diag/diag-wake-watch.service ~/.config/systemd/user/
    chmod +x ~/diag/diag ~/diag/wifi-recover ~/diag/wake-watch
    ln -sf ~/diag/diag ~/.local/bin/diag
    systemctl --user daemon-reload
    systemctl --user enable --now diag-wake-watch.service      # optional: snapshot after every wake

Then `diag summary`, or `diag` for the full report. `wifi-recover` is run as `sudo ~/diag/wifi-recover reset`
(sudo may not find `~/.local/bin`). `diag` also reads `~/sleep-tests/sleep-drain.py` if you have set up
[sleep/sleep-drain.py](../sleep/sleep-drain.py).

The Wi-Fi section assumes the Broadcom card (PCI vendor 14e4); the Touch Bar section assumes the t1bridge
services from [touchbar-t1bridge](../touchbar-t1bridge).

Remove: `systemctl --user disable --now diag-wake-watch.service`, then delete `~/diag` and the unit file.
