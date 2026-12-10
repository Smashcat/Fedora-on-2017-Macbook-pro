# Intel GPU for the panel, Radeon switched off

For the 2017 15" MacBookPro14,3 (Intel HD 630 + Radeon Pro 560). Tried on one
machine: with the Radeon off, idle draw on battery dropped from about 18.0 W to
about 12.7 W (screen at 28%, `balanced-battery` tuned profile, nothing running).
Sleep/resume with the Radeon off has not been tested.

What we found on this machine:

- The firmware picks which GPU drives the panel at power-on, from the EFI
  variable `gpu-power-prefs-fa4ce28d-b62f-4c99-9cc3-6815686e30f9`. Writing
  `07 00 00 00 01 00 00 00` (Intel) or `... 00 ...` (Radeon) with
  [`gpuswitch`](https://codeberg.org/barise/mbp2016linux/src/branch/main/2-gpu/gpuswitch)
  takes effect after a full power-off. Verified: Intel then drives `eDP-1`.
- The Radeon then stays powered. `amdgpu` logs `Runtime PM not available`, so
  `power/control=auto` does nothing.
- `vga_switcheroo` is present and can switch the Radeon off, but doing that
  while a desktop is running can kill the session. So it is done at boot,
  before the display manager (this is the approach in the repo above).

## Install

```sh
sudo install -m 755 gpu-power/amd-dgpu-off /usr/local/libexec/amd-dgpu-off
sudo restorecon -v /usr/local/libexec/amd-dgpu-off
sudo install -m 644 gpu-power/amd-dgpu-off.service /etc/systemd/system/amd-dgpu-off.service
sudo systemctl daemon-reload
sudo systemctl enable amd-dgpu-off.service
```

Then power off and on. Check:

```sh
sudo cat /sys/kernel/debug/vgaswitcheroo/switch      # DIS should be Off
journalctl -b -u amd-dgpu-off.service
```

## Not tried: deeper CPU sleep with `pcie_aspm=force`

After the Radeon is off, idle draw on battery was about 12 W (28% brightness). `powertop` showed why it is not
lower: the cores idle fine (C7/C10 about 80% of the time), but the CPU **package never leaves PC2/PC3**
(PC2 18%, PC3 49%, PC6 and deeper 0%). Deep package sleep is usually worth several watts on this class of laptop.

The kernel log explains the likely cause:

```
ACPI FADT declares the system doesn't support PCIe ASPM, so disable it
```

Apple's firmware tells Linux that ASPM is not supported, so the kernel switches it off entirely. Because of that:

- `echo powersupersave | sudo tee /sys/module/pcie_aspm/parameters/policy` has no effect (the policy stays
  `[default]`).
- Runtime PM `auto` on the NVMe drive (Samsung PM961) changes nothing. It stays `active`, and the draw did not move.
  The BCM43602 WiFi card was not tried, because an ssh session over WiFi would drop if it misbehaved.

What nobody has tried here is overriding the firmware's flag with the kernel parameter `pcie_aspm=force`. It may
get the package into PC6 or deeper, or it may not: the T1's USB controller, the Thunderbolt controllers and other
devices can still hold the package up. These PCI devices had `power/control` set to `on` while idle: the xHCI USB
controller, the NVMe drive, the WiFi card, and the two Thunderbolt USB controllers (the last two come from a local
udev rule on the test machine, not from this repo). The xHCI controller carries the T1 and Touch Bar, so leave it alone
first.

Risks: PCIe link errors or a hang with the NVMe drive, WiFi or Thunderbolt. A hang with the root disk is the one to
worry about, so try it as a **one-time** boot first, not with `grubby`:

1. At the GRUB menu press `e` on the Fedora entry, add `pcie_aspm=force` to the end of the line that starts with
   `linux`, and press Ctrl+X. Nothing is saved; the next normal boot is unchanged.
2. `cat /sys/module/pcie_aspm/parameters/policy` should now show a policy you can change, and `sudo lspci -vv`
   should show `ASPM L1 Enabled` on some links. Then try `echo powersave | sudo tee` or `powersupersave` into the
   policy file.
3. Check `journalctl -k -b | grep -Ei "aer|pcie|nvme"` for errors, and use the machine normally for a while
   (suspend, WiFi load, disk load).
4. Measure: `sudo powertop --time=30 --csv=/tmp/powertop.csv` and look at the package C-state table for PC6 or
   deeper, or read the draw unplugged and idle. This battery has no `power_now`, so multiply
   `/sys/class/power_supply/BAT0/current_now` by `voltage_now`.
5. Only if all of that is clean, make it permanent with `sudo grubby --update-kernel=ALL --args=pcie_aspm=force`
   (remove it with `--remove-args=pcie_aspm=force`).

If you try it, a note on what happened (including failures) would help the next person.

## Undo the Radeon-off service

If the screen stays black, ssh in (or boot with `amd_dgpu_keep` added to the
kernel command line, which makes the script skip itself) and run:

```sh
sudo systemctl disable --now amd-dgpu-off.service
```

To go back to the Radeon as the main GPU: `sudo gpuswitch -d`, then power off.
