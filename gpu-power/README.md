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

## Undo

If the screen stays black, ssh in (or boot with `amd_dgpu_keep` added to the
kernel command line, which makes the script skip itself) and run:

```sh
sudo systemctl disable --now amd-dgpu-off.service
```

To go back to the Radeon as the main GPU: `sudo gpuswitch -d`, then power off.
