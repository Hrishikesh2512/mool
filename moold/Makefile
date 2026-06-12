# moold sensor build. Host needs: clang, llvm, bpftool (Arch pkg `bpf`),
# and a running kernel with /sys/kernel/btf/vmlinux (CONFIG_DEBUG_INFO_BTF).
ARCH    ?= $(shell uname -m | sed -e 's/x86_64/x86/' -e 's/aarch64/arm64/')
CLANG   ?= clang
BPFTOOL ?= bpftool

all: mool_sensor.bpf.o mool_sensor.skel.h

vmlinux.h:
	$(BPFTOOL) btf dump file /sys/kernel/btf/vmlinux format c > $@

mool_sensor.bpf.o: mool_sensor.bpf.c mool_events.h vmlinux.h
	$(CLANG) -g -O2 -Wall -target bpf -D__TARGET_ARCH_$(ARCH) -c $< -o $@

# Unused by the Python consumer; kept current for the planned C rewrite
# of the hot path.
mool_sensor.skel.h: mool_sensor.bpf.o
	$(BPFTOOL) gen skeleton $< > $@

# Round-trip the object through the verifier without starting moold (root).
verify: mool_sensor.bpf.o
	$(BPFTOOL) prog loadall $< /sys/fs/bpf/mool-verify
	rm -rf /sys/fs/bpf/mool-verify

clean:
	rm -f mool_sensor.bpf.o mool_sensor.skel.h vmlinux.h

.PHONY: all clean verify
