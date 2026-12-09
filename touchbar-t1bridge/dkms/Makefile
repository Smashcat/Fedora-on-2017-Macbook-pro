KDIR ?= /lib/modules/$(shell uname -r)/build
SUBS := t1-cfgsel appletbdrm-t1 uvcvideo-t1 v4l2loopback acpi_call
.PHONY: all clean
all:
	set -e; for d in $(SUBS); do $(MAKE) -C $(KDIR) M=$(CURDIR)/$$d modules; done
clean:
	for d in $(SUBS); do $(MAKE) -C $(KDIR) M=$(CURDIR)/$$d clean; done
