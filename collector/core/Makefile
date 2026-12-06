# Builds the CO-RE eBPF collector and the netlink socket poller. Needs clang, libbpf-dev and
# bpftool; vmlinux.h is generated from the running kernel's BTF.
OUT ?= build
ARCH := $(shell uname -m | sed -e 's/x86_64/x86/' -e 's/aarch64/arm64/')
CFLAGS := -O2 -g -Wall

all: $(OUT)/core_collector $(OUT)/sockdiag

$(OUT):
	mkdir -p $(OUT)

$(OUT)/vmlinux.h: | $(OUT)
	bpftool btf dump file /sys/kernel/btf/vmlinux format c > $@

$(OUT)/probes.bpf.o: probes.bpf.c $(OUT)/vmlinux.h
	clang -O2 -g -target bpf -D__TARGET_ARCH_$(ARCH) -I$(OUT) -c $< -o $@

$(OUT)/probes.skel.h: $(OUT)/probes.bpf.o
	bpftool gen skeleton $< > $@

$(OUT)/core_collector: core_collector.c $(OUT)/probes.skel.h
	cc $(CFLAGS) -I$(OUT) $< -o $@ -lbpf -lelf -lz

$(OUT)/sockdiag: sockdiag.c | $(OUT)
	cc $(CFLAGS) $< -o $@

clean:
	rm -rf $(OUT)

.PHONY: all clean
