# Fedora on a 2017 MacBook Pro with Touch Bar

A setup script, a ported Touch Bar driver and notes for running Fedora on a 15" 2017 MacBook Pro
(`MacBookPro14,3`, T1 chip, Intel + AMD Radeon graphics).

> **Tested on one machine only**: MacBookPro14,3, Fedora 45, December 2026. The script has been run
> from start to finish on a clean **Fedora Workstation** install with the default GNOME desktop
> (kernel 7.3.8), and the result worked without extra steps. The fixes were developed on the same
> machine with KDE Plasma (kernels 7.3.6 and 7.3.8). Back up your data, read the script before
> running it, and use it at your own risk. This is not affiliated with Apple or the Fedora Project.

## Status

| Part | Result on the test machine |
|---|---|
| Keyboard, trackpad | Work without changes |
| Graphics | Works without changes (AMD GPU drives the screen). An optional [Intel-only setup](gpu-power/README.md) saved about 5 W at idle, see [Graphics](#graphics) |
| Speakers | Work. An optional [crossover](#speaker-crossover-optional) improves the sound |
| Headphone jack, microphone | Work |
| Wi-Fi (BCM43602) | 5 GHz and good speed with the calibration file. An optional [patch](#80-mhz-wi-fi-optional) unlocks 80 MHz channels |
| Touch Bar | Esc, brightness, volume and media keys appear, including after a reboot |
| USB-C hot-plugging | A USB drive can be unplugged and replugged repeatedly |
| Suspend / resume | Works with the fixes, in short tests. Hibernate not tested. See [Sleep](#sleep) |
| Bluetooth | **Poor, not fixed**. See [bluetooth/](bluetooth/README.md) |
| Webcam | Works |
| Touch ID, ambient light sensor | Not supported or not set up |
| Custom Touch Bar graphics | Optional and experimental, see [touchbar-t1bridge/](touchbar-t1bridge/README.md) |

A 13" `14,2` has had a shorter round of testing: it runs, and after two fixes it sleeps and wakes. Other models
with the same chips (`13,2`, `13,3`) may work. They are untested, and the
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

Use **Fedora Workstation**. The default GNOME desktop and KDE Plasma have both been used on the test
machine, with working sleep. Other desktops have not been checked.

Boot the Fedora USB stick by holding **Option**. Delete only the placeholder partition and install
into that space. Leave the macOS partitions alone. Later, hold **Option** at start-up to choose
between macOS and Fedora.

**Reinstalling over an earlier Linux install?** Back up first. There is no placeholder, so delete
only the old Linux partitions (on the test machine, a 2 GB `ext4` `/boot` and a large `btrfs` one).
**Do not delete or format** the small EFI partition, which macOS shares and which holds Apple's own
files, or the macOS (`APFS`) partition. Reuse the EFI partition as `/boot/efi`.

### Have another way online

Use a USB-C Ethernet adapter or a USB Wi-Fi adapter for the setup. Before the fix, the built-in
Wi-Fi offered only 2.4 GHz with a very weak signal. The script downloads a few hundred MB,
including the Linux kernel source for the audio driver.

## Install

> **First, stop the Mac going to sleep.** Until the script has run and you have rebooted, it may not
> wake again. Turn off **Automatic Suspend** on both battery and mains (GNOME: Settings, Power),
> keep the lid open and leave the charger plugged in. You can turn it back on afterwards.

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
`--skip-usbc`. `--skip-suspend` leaves sleep settings alone, but without the fixes the Mac does not wake reliably.

## Speaker crossover (optional)

Each side has a tweeter and a woofer, and Linux sends the full sound to both, so it comes out flat.
This adds a 2 kHz crossover (4th order Linkwitz-Riley) in PipeWire: treble goes to the tweeters and
bass to the woofers. It also adds bass, mid and treble controls, set by default to a fuller sound
chosen by ear on the test machine. It sounded better there, but it does not reproduce the tone
shaping that macOS applies. The idea for the crossover came from
[a comment on r/linux_on_mac](https://www.reddit.com/r/linux_on_mac/s/nz6shyR4W4).

Once sound works, run this in the repo folder **as your normal user, without sudo**:

    python3 speakers/macbook-speakers.py install

It starts straight away and at each login, for your user only. It installs:

- a PipeWire filter, attached to the built-in speakers only (AirPlay, HDMI and other outputs are
  not touched)
- `macbook-speakers.service`, which returns to plain stereo while headphones are plugged in, because
  they share the output with the speakers

Sound settings then call the speakers **Analog Surround 4.0**; leave that selected. In the speaker
test, "rear" plays on the same side as "front", which is expected.

### Set the sound to your own taste

Play some music, unplug any headphones and run:

    python3 speakers/macbook-speakers.py tune

| Type, then press Enter | Effect |
|---|---|
| `0` | Crossover only, no tone shaping |
| `1`, `2`, `3` | Presets: Warmer, Clearer, Fuller (the default) |
| `b+` `b-` | More or less bass |
| `m+` `m-` | More or less mid |
| `t+` `t-` | More or less treble |
| `s` | Save and finish |
| `q` | Finish without saving |

Changes are heard immediately. Each control goes up to 6 dB either way. Everything is lowered to make
room for any boost, so boosts do not cause clipping, but the overall volume is a little lower. Your
choice is saved in `~/.config/macbook-speakers/tone.json` and kept if you run `install` again.

The "rear" channels are really the woofers, so moving **Fade** in sound settings changes the tone.
Keep it in the middle. `tune` offers to even the levels out if they differ.

To see what is active, or to go back to the original sound:

    python3 speakers/macbook-speakers.py status
    python3 speakers/macbook-speakers.py remove

Tested on the test machine with GNOME: speakers, plugging and unplugging headphones, sleep, reboot
and the speaker test (headphones and sleep before the tone controls were added). It was added after
the clean-install test.

## 80 MHz Wi-Fi (optional)

With Fedora's driver the card stayed at 40 MHz channel width even when the router offered 80 MHz
(the same limit has been reported on 2015-2017 iMacs outside the USA). Linux sends the card a
country setting, and the card's table for it (`GB`, here) has no 80 MHz channels. Other settings in
the calibration file are ignored while Linux keeps sending its own.

[wifi/macbook-wifi-80mhz.sh](wifi/macbook-wifi-80mhz.sh) builds a copy of the kernel's own `brcmfmac`
driver with one change: it no longer sends the card a country (Linux still applies its own limits for
your country), so the card uses the country and revision in its calibration file. It also sets that
file to `GB`, revision 3. It checks the built driver against Fedora's before installing it.

    sudo bash wifi/macbook-wifi-80mhz.sh install
    sudo reboot
    bash wifi/macbook-wifi-80mhz.sh status

On the test machine the link went from 40 MHz to 80 MHz and downloads to it rose from about 196 to
about 300 Mbit/s over Wi-Fi. Uploads did not change. It was checked after a reboot and after sleep
and wake. A connection to a 2.4 GHz network also worked, but the band was not confirmed from the
connection itself, so check yours if you rely on 2.4 GHz.

- **Tested for `GB` revision 3 only, on one machine.** Other countries need a revision found by
  trial: `install --country DE --regrev N`, then `status` should show channels with 80 MHz. Use only
  your own country. Other settings can allow channels or power levels that are not legal where you are.
- **Run `install` again after every kernel update.** Until then the new kernel uses Fedora's driver
  (Wi-Fi works, at 40 MHz). This fallback is by design but has not been tried with a real update.
- **It runs a modified copy of a kernel driver.** If Wi-Fi misbehaves, remove it:

      sudo bash wifi/macbook-wifi-80mhz.sh remove
      sudo reboot

  That deletes the patched driver and restores the original calibration file.
- The idea came from [taprobane99/iMac5KLinux](https://github.com/taprobane99/iMac5KLinux) and
  [Bogdan7c/macbook-bcm43602-wifi-fix](https://github.com/Bogdan7c/macbook-bcm43602-wifi-fix). The
  patch here was written separately and is only a few lines.

## What the script does

It runs as root. First it upgrades the whole system, rebuilds any missing initramfs, installs
build tools, and stops if a newer kernel needs a reboot. Then:

| Step | Change | Why |
|---|---|---|
| Audio | Builds [davidjo/snd_hda_macbookpro](https://github.com/davidjo/snd_hda_macbookpro) at a pinned commit, patched for kernel 7.3 and for sound after sleep | The speakers need this CS8409 driver |
| Touch Bar | Installs [touchbar-driver/](touchbar-driver/README.md) with DKMS, plus `touchbar-handover.service` | Fedora's kernel has no driver enabled for it |
| Wi-Fi | Downloads a calibration file to `/lib/firmware/brcm/`, turns off power saving, sets the country, disables two driver features (`feature_disable=0x82000`) | 5 GHz and stability |
| Sleep | Installs a sleep hook and `macbook-nvme-d3cold.service`; turns hibernate off | The Mac does not wake reliably without them |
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

### Installing the Wi-Fi file by hand

Only needed if the script warns that it could not download or verify the file.

    wget -O brcmfmac43602-pcie.txt https://gist.githubusercontent.com/MikeRatcliffe/9614c16a8ea09731a9d5e91685bd8c80/raw/bd7af7c6f01df3ccee1471d36cb8df15d618a6aa/brcmfmac43602-pcie.txt
    echo "b109f3e6663b0e888c2559e36f7e0109f2a3a6b9765786d11f849f16d4b32d06  brcmfmac43602-pcie.txt" | sha256sum -c

Continue only if that prints `OK`:

    sed -i -e 's/\r$//' -e 's/^macaddr=.*/macaddr=00:90:4c:0d:f4:3e/' brcmfmac43602-pcie.txt
    sudo install -m 644 brcmfmac43602-pcie.txt /lib/firmware/brcm/
    sudo reboot

If the gist has gone, look for a `brcmfmac43602-pcie.txt` in the comments and attachments of the
kernel bug above. Such a file will not match the checksum, so read it before installing it, and
treat it as untested.

## After every kernel update

The audio driver is **not** rebuilt automatically. Boot the new kernel, then, in the repo folder:

    git pull
    sudo bash macbook-setup.sh --skip-touchbar --skip-wifi --skip-suspend --skip-usbc

If you installed the [80 MHz Wi-Fi patch](#80-mhz-wi-fi-optional), run
`sudo bash wifi/macbook-wifi-80mhz.sh install` again too.

The Touch Bar driver is rebuilt by DKMS, but a new kernel can break either driver. This was done
successfully going from 7.3.6 to 7.3.8: sound, Touch Bar, Wi-Fi and sleep all worked afterwards. Going from 7.3.8 to
7.3.11 also worked, with the [T1Bridge Touch Bar](touchbar-t1bridge/README.md) rebuilding itself and the two
commands above re-run: sound and 5 GHz Wi-Fi worked. Sleep has not been checked on 7.3.11.

## Check it worked

| Part | Command | Expected |
|---|---|---|
| Speakers | `speaker-test -c 2 -t wav -l 1` | "Front left", "front right" |
| Touch Bar | look at it, after a reboot | Esc and media keys |
| Wi-Fi | `iw phy phy0 info \| grep Band` | `Band 1` and `Band 2` (the phy number may differ) |
| USB-C | unplug a drive, plug it in again, `lsblk` | The drive comes back |
| Sleep | save your work, close the lid for a minute, then open it | Wakes within seconds with screen, Wi-Fi, sound and Touch Bar |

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

By default the built-in screen is connected to the AMD GPU, which is therefore always on, and Linux
cannot switch it off on its own (`amdgpu` reports "Runtime PM not available"). Expect shorter battery
life than under macOS.

**Optional and experimental:** [gpu-power/](gpu-power/README.md) makes the Intel GPU drive the screen and
switches the Radeon off at boot. A small `gpu-select` script changes the firmware's GPU choice (it takes
effect after a full power-off) and can power the Radeon on again for a session. On the test machine,
idle draw on battery went from about 18.0 W to about 12.7 W. This is not part of `macbook-setup.sh`: it
writes a firmware setting, needs a full power-off, and has been tried on one machine only. Sleep and
resume with the Radeon off have not been tested.

**Battery tip:** check `tuned-adm active` while unplugged. On the test machine it was
`throughput-performance`, a server profile that keeps the CPU near 3.5 GHz at idle, and
`sudo tuned-adm profile balanced-battery` saved about 1.4 W at idle (`tuned-adm list` shows what your
install offers). The profile follows the power source: on the test machine `tuned-adm active` read
`balanced` on AC and `balanced-battery` when unplugged. Its `/etc/tuned/ppd.conf` has
`battery_detection=true` and a `[battery]` section mapping `balanced` to `balanced-battery`, so plain
`balanced` is enough there. Check `tuned-adm active` on battery to see what your install does.

## Sleep

Suspend (S3, "deep") works on the test machine with the fixes below: three lid-close cycles in a
row woke with the screen, Wi-Fi, sound, Touch Bar and USB working, and the microphone was checked
after a later wake. That is a short test, so save
your work until you trust it. Hibernate is untested and left switched off.

| Problem | Fix |
|---|---|
| The Mac hung or took minutes to wake, because of the Thunderbolt controllers | [sleep/macbook-sleep-hook](sleep/macbook-sleep-hook) detaches them before sleep and rescans after |
| The Wi-Fi card stopped responding | The same hook forbids D3cold on the card and its port |
| No sound after waking: the audio driver has no wake-up code | [sleep/audio-wake-patch.py](sleep/audio-wake-patch.py) makes it set the hardware up again |
| SSD power state | `macbook-nvme-d3cold.service` keeps it out of D3cold. On a 13" `14,2`, where an earlier version missed Apple's own SSD, the Mac lost its disk on waking |
| 13" `14,2`: the Mac woke again a few seconds after sleeping | The hook unloads the Wi-Fi driver for the sleep on this model. With the driver loaded it woke even with every wake source off |

Anything plugged into USB-C is disconnected when the Mac goes to sleep and found again after it
wakes. Unmount drives before closing the lid.

Check that your desktop's power settings put the Mac to sleep on lid close, if that is what you want.

If it does not wake, hold the power button. To turn sleep off:

    sudo rm /usr/lib/systemd/system-sleep/macbook-sleep-hook
    sudo systemctl mask sleep.target suspend.target

`s2idle` did **not** work here: the Mac never woke from it.

### Battery use while asleep

One overnight closed-lid test on the test machine (unplugged, 15.2 hours) used 3.5% of the battery:
**0.23% an hour**, about 0.15 W. At that rate hibernate would add little, and it stays untested and off.
To measure your own, start the logger, unplug the charger, close the lid, and leave it for a few hours:

    systemd-run --user --unit=sleep-drain-logger python3 sleep/sleep-drain.py log 10

Open the lid, leave it unplugged for a minute so the logger writes a row, then run
`python3 sleep/sleep-drain.py report` and stop the logger with `systemctl --user stop sleep-drain-logger`.
The report lists each sleep it finds and ignores any stretch where the charger was connected. The log is
`~/sleep-tests/drain.csv`.

### Known issue: built-in Wi-Fi cannot join 5 GHz after sleep

On both test machines (`14,3` and `14,2`) the built-in Wi-Fi card (BCM43602) can stop joining a 5 GHz network after waking. It scans and
sees the network, but every join ends in `CTRL-EVENT-ASSOC-REJECT ... status_code=16`. **A 2.4 GHz network still
works**, and restarting the Mac brings 5 GHz back. It was seen after sleeps of 15 hours, 25 hours and about
9 minutes, so it does not take a long sleep.

What was tried while it was failing, none of which brought 5 GHz back:

- WPA2 and WPA3 profiles, and a new random MAC address;
- unloading and reloading `brcmfmac`, a PCI reset, and removing the card from the bus and rescanning;
- unloading `brcmfmac` before sleep and loading it after waking, also with the hook's `d3cold_allowed=0` for the card
  turned back to 1 (the firmware lists no power resource for the card, so it was probably never powered off);
- restarting the router, which points to the Mac's card and not to the router.

So there is no fix yet. If your router gives 2.4 GHz its own network name, save it on the Mac as a fallback, or
use a USB Wi-Fi adapter. The scripts in [diag/](diag/) (`diag summary`, and a snapshot after every wake) capture
the state if you want to report it.

## Undo

If you installed the speaker crossover, first run, without sudo:
`python3 speakers/macbook-speakers.py remove`. If you installed the 80 MHz Wi-Fi patch, run
`sudo bash wifi/macbook-wifi-80mhz.sh remove`. Then:

    sudo systemctl disable --now touchbar-handover macbook-nvme-d3cold
    sudo systemctl unmask hibernate.target hybrid-sleep.target suspend-then-hibernate.target
    sudo rm /usr/lib/systemd/system-sleep/macbook-sleep-hook
    sudo rm /etc/systemd/system/macbook-nvme-d3cold.service /usr/local/sbin/macbook-nvme-d3cold.sh
    sudo rm /etc/systemd/system/touchbar-handover.service
    sudo rm /usr/local/sbin/touchbar-handover.sh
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
- [mihneadevries/mbp14-3-linux-sleep-fix](https://github.com/mihneadevries/mbp14-3-linux-sleep-fix): the idea of removing the Thunderbolt controllers around sleep
- [A commenter on r/linux_on_mac](https://www.reddit.com/r/linux_on_mac/s/nz6shyR4W4): the speaker crossover, and the pointer to the 80 MHz Wi-Fi work
- [taprobane99/iMac5KLinux](https://github.com/taprobane99/iMac5KLinux) and [Bogdan7c/macbook-bcm43602-wifi-fix](https://github.com/Bogdan7c/macbook-bcm43602-wifi-fix): the idea behind the 80 MHz Wi-Fi patch

Put together with help from Claude (Anthropic).

## Contributing

Reports from other models, Fedora versions and kernels are welcome. Include your model
(`cat /sys/class/dmi/id/product_name`), kernel (`uname -r`) and the setup log. Check logs for
serial numbers, MAC addresses and network names before posting them.

Do not commit Apple or Broadcom firmware.

## Licence

The setup script, `bluetooth/hex2hcd.py`, `speakers/macbook-speakers.py`, `wifi/macbook-wifi-80mhz.sh`
and the documentation are under the [MIT licence](LICENSE).

Exceptions:

- [touchbar-driver/](touchbar-driver/) is **GPL-2.0** (see [touchbar-driver/LICENSE](touchbar-driver/LICENSE)).
- `sleep/audio-wake-patch.py` is **GPL-2.0**, like the driver it modifies.
- The kernel 7.3 audio patch embedded in `macbook-setup.sh` quotes and adapts GPL-2.0 code from the
  audio driver and the Linux kernel, and those parts remain under GPL-2.0.

- The few lines that `wifi/macbook-wifi-80mhz.sh` adds to the kernel's `brcmfmac` driver become part
  of that driver, and the kernel's own licence terms apply to the copy it builds.

Third-party downloads keep their own terms.
