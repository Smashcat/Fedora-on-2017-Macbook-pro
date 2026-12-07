# Fedora on a 2017 MacBook Pro with Touch Bar

A setup script, a ported Touch Bar driver and notes for running Fedora on a 15" 2017 MacBook Pro
(`MacBookPro14,3`, T1 chip, Intel + AMD Radeon graphics).

> **Tested on one machine only**: MacBookPro14,3, Fedora 45, kernel 7.3.6, December 2026.
> The fixes were worked out step by step, and the script in its current form **has not been run
> end to end on a fresh install**. Back up your data, read the script before running it, and use
> it at your own risk. This is not affiliated with Apple or the Fedora Project.

## Status

| Part | Result on the test machine |
|---|---|
| Keyboard, trackpad | Work without changes |
| Graphics | Works without changes (AMD GPU drives the screen, see below) |
| Speakers | Work |
| Headphone jack, microphone | Not tested |
| Wi-Fi (BCM43602) | 5 GHz and good speed with the calibration file |
| Touch Bar | Esc, brightness, volume and media keys appear. Starting automatically after a reboot is not confirmed |
| USB-C hot-plugging | Fix applied; not thoroughly tested |
| Suspend / resume | Workaround installed, **not tested** |
| Bluetooth | **Poor, not fixed**. See [bluetooth/](bluetooth/README.md) |
| Webcam | Not tested |
| Touch ID, custom Touch Bar graphics, ambient light sensor | Not supported or not set up |

Other models with the same chips (`13,2`, `13,3`, `14,2`) may work. They are untested, and the
13" models differ in graphics and possibly other parts.

## Before you start

### Keep macOS on the disk

On the test machine, erasing macOS completely left the T1 chip stuck in recovery mode: the Touch
Bar stayed dark, even in macOS Recovery, and `lsusb` showed `05ac:1281` instead of
`05ac:8600 ... iBridge`. Reinstalling macOS fixed it. So dual boot, and keep a small macOS
partition (about 50 GB).

1. If macOS is already gone, reinstall it with Internet Recovery (hold **Cmd+Option+R** at start-up).
2. Run Software Update until nothing is left.
3. In Disk Utility, choose the disk, then **Partition**, and add a FAT partition as a placeholder
   for Linux.

### Install Fedora

Boot the Fedora USB stick by holding **Option**. Delete only the placeholder partition and install
into that space. Leave the macOS partitions alone. Later, hold **Option** at start-up to choose
between macOS and Fedora.

### Have another way online

Use a USB-C Ethernet adapter or a USB Wi-Fi adapter for the setup. Before the fix, the built-in
Wi-Fi offered only 2.4 GHz with a very weak signal. The script downloads a few hundred MB,
including the Linux kernel source for the audio driver.

## Install

Update Fedora and reboot into the newest kernel:

    sudo dnf upgrade --refresh -y
    sudo reboot

Then:

    git clone https://github.com/Smashcat/Fedora-on-2017-Macbook-pro.git
    cd Fedora-on-2017-Macbook-pro
    sudo bash macbook-setup.sh --country XX

Replace `XX` with the two-letter code of **the country you are in** (`GB`, `US`, `DE`, ...). It
sets the radio rules your Wi-Fi follows.

Read the summary at the end, then `sudo reboot`. Details are in `/var/log/macbook-setup.log`.

To leave parts out, add `--skip-audio`, `--skip-touchbar`, `--skip-wifi`, `--skip-suspend` or
`--skip-usbc`.

## What the script does

It runs as root. First it upgrades the whole system, rebuilds any missing initramfs, installs
build tools, and stops if a newer kernel needs a reboot. Then:

| Step | Change | Why |
|---|---|---|
| Audio | Builds [davidjo/snd_hda_macbookpro](https://github.com/davidjo/snd_hda_macbookpro) at a pinned commit, patched for kernel 7.3 | The speakers need this CS8409 driver |
| Touch Bar | Installs [touchbar-driver/](touchbar-driver/README.md) with DKMS, plus `touchbar-handover.service` | Fedora's kernel has no driver enabled for it |
| Wi-Fi | Downloads a calibration file to `/lib/firmware/brcm/`, turns off power saving, sets the country, disables two driver features (`feature_disable=0x82000`) | 5 GHz and stability |
| Suspend | `macbook-nvme-d3cold.service` | Stops the SSD entering a sleep state it may not wake from |
| USB-C | udev rule keeping the Thunderbolt USB controllers awake | They did not wake when something was plugged in. Uses a little more battery |

### Third-party downloads

- **Audio driver**: pinned to a tested commit. To try a newer one:
  `sudo SND_HDA_REF=origin/master bash macbook-setup.sh ...`. The driver's installer also
  downloads kernel source from kernel.org.
- **Wi-Fi calibration file**: a community-made file from
  [this gist](https://gist.github.com/MikeRatcliffe/9614c16a8ea09731a9d5e91685bd8c80), see also
  [kernel bug 193121](https://bugzilla.kernel.org/show_bug.cgi?id=193121). It is not an official
  Apple file and may not match your hardware exactly, including its radio power settings. It is
  downloaded rather than stored here, and checked against a SHA-256 sum.
- The file sets the card's MAC address to its generic default, `00:90:4c:0d:f4:3e`. If two such
  machines share a network, give each its own with `WIFI_MAC=aa:bb:cc:dd:ee:ff` on the first install.

## After every kernel update

The audio driver is **not** rebuilt automatically. Boot the new kernel, then:

    sudo bash macbook-setup.sh --skip-touchbar --skip-wifi --skip-suspend --skip-usbc

The Touch Bar driver is rebuilt by DKMS, but a new kernel can break either driver.

## Check it worked

| Part | Command | Expected |
|---|---|---|
| Speakers | `speaker-test -c 2 -t wav -l 1` | "Front left", "front right" |
| Touch Bar | look at it, after a reboot | Esc and media keys |
| Wi-Fi | `iw phy phy0 info \| grep Band` | `Band 1` and `Band 2` (the phy number may differ) |
| USB-C | unplug a drive, plug it in again, `lsblk` | The drive comes back |
| Suspend | save your work, `systemctl suspend`, wake | Screen, Wi-Fi, sound and Touch Bar all return |

## Troubleshooting

- **`env: 'bash\r': No such file or directory`**: the file got Windows line endings. Run
  `sed -i 's/\r$//' macbook-setup.sh touchbar-driver/install.sh`.
- **Audio build fails**: the kernel is probably newer than the driver supports. Look for
  `error:` in the log.
- **`SSL error ... signing_key.pem`** during the audio install: harmless. The module is installed
  unsigned.
- **Touch Bar dark**: check `lsusb | grep 05ac`. `1281` means the T1 is in recovery mode (see
  "Keep macOS on the disk"). With `8600`, check `journalctl -b -u touchbar-handover`.
- **Kernel install ends with `dracut ... failed`**: do not reboot into that kernel yet. Run
  `sudo dnf upgrade --refresh`, then `sudo dracut --force --kver <version>`.

## Graphics

On the test machine the built-in screen is connected to the AMD GPU, which is therefore always on.
There is no automatic switching to the Intel GPU. Expect shorter battery life than under macOS.

## Undo

    sudo systemctl disable --now macbook-nvme-d3cold touchbar-handover
    sudo rm /etc/systemd/system/{macbook-nvme-d3cold,touchbar-handover}.service
    sudo rm /usr/local/sbin/{macbook-nvme-d3cold,touchbar-handover}.sh
    sudo rm /etc/udev/rules.d/99-thunderbolt-usb-awake.rules
    sudo rm /etc/NetworkManager/conf.d/99-wifi-powersave-off.conf
    sudo rm /etc/modprobe.d/{brcmfmac,cfg80211-regdom}.conf
    sudo rm /lib/firmware/brcm/brcmfmac43602-pcie.txt
    sudo dkms remove appleibridge/0.2-t1port --all
    sudo rm /lib/modules/*/updates/codecs/cirrus/snd-hda-codec-cs8409.ko
    sudo depmod -a
    sudo reboot

Skip any line for a step you did not run. The system upgrade and installed packages stay.

## Credits

- [davidjo](https://github.com/davidjo/snd_hda_macbookpro): CS8409 audio driver
- Ronald Tschalär ([roadrunner2](https://github.com/roadrunner2/macbook12-spi-driver)): original Touch Bar driver
- [F13-Kr1pt0n](https://github.com/F13-Kr1pt0n/macbook-pro-touchbar-driver): the fork this port starts from
- MikeRatcliffe and the kernel bug 193121 contributors: Wi-Fi calibration file

Put together with help from Claude (Anthropic).

## Contributing

Reports from other models, Fedora versions and kernels are welcome. Include your model
(`cat /sys/class/dmi/id/product_name`), kernel (`uname -r`) and the setup log. Check logs for
serial numbers, MAC addresses and network names before posting them.

Do not commit Apple or Broadcom firmware.

## Licence

The setup script, `bluetooth/hex2hcd.py` and the documentation are under the [MIT licence](LICENSE).

Exceptions:

- [touchbar-driver/](touchbar-driver/) is **GPL-2.0** (see [touchbar-driver/LICENSE](touchbar-driver/LICENSE)).
- The kernel 7.3 audio patch embedded in `macbook-setup.sh` quotes and adapts GPL-2.0 code from the
  audio driver and the Linux kernel, and those parts remain under GPL-2.0.

Third-party downloads keep their own terms.
