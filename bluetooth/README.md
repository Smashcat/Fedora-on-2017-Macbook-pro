# Bluetooth: not working properly (help welcome)

The Bluetooth chip (Broadcom BCM20703A2, Apple variant, on a serial line) works only at its slow
default speed. The kernel log shows:

    Bluetooth: hci0: BCM: failed to write update baudrate (-16)
    Bluetooth: hci0: BCM: firmware Patch file not found, tried:
    Bluetooth: hci0: BCM: 'brcm/BCM.hcd'

Expect low-data devices (mice, keyboards) to be the best case. Phone tethering was very poor on
the test machine. Headphone audio was not tested.

## What was tried

Apple's firmware from the same Mac's macOS was converted with [hex2hcd.py](hex2hcd.py) and
installed as `/lib/firmware/brcm/BCM.hcd`, with the starter program followed by the updater. It
did **not** fix Bluetooth. The steps below are for anyone who wants to take the experiment further;
read the warning under them first.

### 1. Copy the files out of macOS

Start the Mac in macOS (hold **Option** at start-up). Plug in a USB stick formatted as FAT or
exFAT, open Terminal, and run the following, replacing `STICK` with the stick's name:

    cp /usr/share/firmware/bluetooth/BCM20703-MiniDriver-uart.hex /usr/share/firmware/bluetooth/BCM20703-Updater.hex /Volumes/STICK/

If the files are not there, `ls /usr/share/firmware/bluetooth/` shows what your macOS version has.

### 2. Convert and install them in Fedora

Start Fedora, plug in the stick, and open a terminal in this `bluetooth` folder:

    cp /run/media/$USER/STICK/BCM20703-*.hex .
    python3 hex2hcd.py BCM.hcd BCM20703-MiniDriver-uart.hex BCM20703-Updater.hex
    sudo install -m 644 BCM.hcd /lib/firmware/brcm/BCM.hcd
    sudo reboot

### 3. Check the result

    journalctl -k -b | grep -i "bluetooth: hci0"

### Result on the test machine

The chip rejected the first write (`BCM: Patch command fc4c failed (-16)`). It rejects the
baud-rate command the same way when no firmware file is present. The updater-only variant was
generated but not tried.

**This is experimental.** It is not known whether Apple's "Updater" only patches the chip's memory
or can write to it permanently. Try it at your own risk. To undo:
`sudo rm /lib/firmware/brcm/BCM.hcd` and reboot.

Apple's firmware files are not included and must not be committed here. The
winterheart/broadcom-bt-firmware collection has only BCM20703**A1** files, a different chip revision.

## Ideas

- Capture the HCI traffic with `btmon` to see which command is refused first.
- Find out why the vendor baud-rate command (`0xFC18`) is refused.
- Work out how macOS sequences the starter program and the updater.
