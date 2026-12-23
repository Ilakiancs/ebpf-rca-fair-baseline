# Builds the CO-RE eBPF collector and the netlink socket poller. Needs clang, libbpf-dev and
# bpftool; vmlinux.h is generated from the running kernel's BTF.
OUT ?= build
ARCH := $(shell uname -m | sed -e 's/x86_64/x86/' -e 's/aarch64/arm64/')
CFLAGS := -O2 -g -Wall

all: $(OUT)/core_collector $(OUT)/sockdiag

# Culprit pilot (results-aws-culprit/): blame probe, thread sampler and the candidates' workload.
culprit: $(OUT)/blame $(OUT)/threads $(OUT)/burn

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

$(OUT)/blame.bpf.o: blame.bpf.c blame.h $(OUT)/vmlinux.h
	clang -O2 -g -target bpf -D__TARGET_ARCH_$(ARCH) -I$(OUT) -c $< -o $@

$(OUT)/blame.skel.h: $(OUT)/blame.bpf.o
	bpftool gen skeleton $< name blame_bpf > $@

$(OUT)/blame: blame.c blame.h $(OUT)/blame.skel.h
	cc $(CFLAGS) -I$(OUT) $< -o $@ -lbpf -lelf -lz

$(OUT)/threads: threads.c | $(OUT)
	cc $(CFLAGS) $< -o $@

$(OUT)/burn: ../../faults/burn.c | $(OUT)
	cc $(CFLAGS) -static $< -o $@ -lpthread

clean:
	rm -rf $(OUT)

.PHONY: all culprit clean
