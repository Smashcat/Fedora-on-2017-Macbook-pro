# Touch Bar driver for T1 MacBook Pros on Linux 7.x

Licence: **GPL-2.0** (see [LICENSE](LICENSE)). Original driver copyright (c) 2017-2018 Ronald Tschalär.

Source: [F13-Kr1pt0n/macbook-pro-touchbar-driver](https://github.com/F13-Kr1pt0n/macbook-pro-touchbar-driver)
at commit `ecfadc3`, itself a fork of
[roadrunner2/macbook12-spi-driver](https://github.com/roadrunner2/macbook12-spi-driver).

## Modifications (December 2026)

Tested only on a MacBookPro14,3 with kernels 7.3.6 and 7.3.8.

- `apple-ibridge.c`: `struct acpi_driver` no longer exists, so the driver now binds as a
  `platform_driver` to the ACPI-created platform device for `APP7777`.
- `apple-ibridge.c`: the fork's `tb_mode` USB configuration switching is disabled (`#if 0`).
  It called `usb_set_configuration()` from inside a HID probe, which deadlocked `insmod`, and it
  chose configuration 2. The T1 must stay in configuration 1 for this driver.
- `apple-ib-tb.c`: `struct tb_touch` moved above its first use.
- The ambient light sensor module (`apple-ib-als`) is not included.
- New `dkms.conf`, `Makefile` and `install.sh`.

## Install on its own

    sudo bash install.sh

Needs `dkms`, `gcc`, `make` and `kernel-devel` for the running kernel. It installs the modules
with DKMS and adds `touchbar-handover.service`. The service is needed because the driver wants
both iBridge HID interfaces, and `hid-sensor-hub` grabs the second one at boot.
