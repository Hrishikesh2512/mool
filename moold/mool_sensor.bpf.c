// SPDX-License-Identifier: GPL-2.0
/*
 * mool_sensor.bpf.c -- Mool's kernel-space sensor mesh (CO-RE).
 *
 * Two attach points, per the v1 observation policy:
 *
 *   tp_btf/sched_process_exec  GLOBAL.  Process starts are ambient
 *                              telemetry; captures binary path + a bounded
 *                              argv prefix.
 *
 *   lsm/file_open              OPT-IN ONLY.  Bails immediately unless the
 *                              calling task's cgroup is in watched_cgroups
 *                              (populated by moold with the mool-tasks.slice
 *                              subtree).  Unwatched activity never reaches
 *                              the ring buffer -- the privacy boundary is
 *                              enforced here, not in userspace.
 *
 * Build: clang -g -O2 -target bpf (see Makefile). Requires BTF + LSM-BPF.
 */
#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_core_read.h>
#include <bpf/bpf_tracing.h>
#include "mool_events.h"

char LICENSE[] SEC("license") = "GPL";   /* bpf_d_path is GPL-gated */

/* vmlinux.h carries types, not macros -- redefine what we need. */
#define S_IFMT    0170000
#define S_IFREG   0100000
#define O_ACCMODE 00000003

/* Emit at most one event per (cgroup, inode, access-mode) per second. */
#define DEDUP_WINDOW_NS 1000000000ULL

/* ------------------------------------------------------------------ maps */

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, 1024);
	__type(key, __u64);              /* cgroup id */
	__type(value, __u8);
} watched_cgroups SEC(".maps");

struct dedup_key {
	__u64 cgid;
	__u64 ino;
	__u32 acc;                       /* f_flags & O_ACCMODE: don't let a
	                                    read suppress a later write event */
	__u32 pad;
};

struct {
	__uint(type, BPF_MAP_TYPE_LRU_HASH);
	__uint(max_entries, 8192);
	__type(key, struct dedup_key);
	__type(value, __u64);            /* last emit, ns */
} file_dedup SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_RINGBUF);
	__uint(max_entries, 1 << 23);    /* 8 MiB */
} events SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_ARRAY);
	__uint(max_entries, 1);
	__type(key, __u32);
	__type(value, __u64);
} dropped SEC(".maps");

/* --------------------------------------------------------------- helpers */

static __always_inline void count_drop(void)
{
	__u32 zero = 0;
	__u64 *v = bpf_map_lookup_elem(&dropped, &zero);

	if (v)
		__sync_fetch_and_add(v, 1);
}

static __always_inline struct mool_event *reserve_event(__u32 type)
{
	struct mool_event *ev;

	ev = bpf_ringbuf_reserve(&events, sizeof(*ev), 0);
	if (!ev) {
		count_drop();
		return NULL;
	}
	__builtin_memset(ev, 0, sizeof(*ev));
	ev->ts_ns = bpf_ktime_get_ns();
	ev->cgroup_id = bpf_get_current_cgroup_id();
	ev->pid = bpf_get_current_pid_tgid() >> 32;
	ev->type = type;
	bpf_get_current_comm(ev->comm, sizeof(ev->comm));
	return ev;
}

/* ----------------------------------------------------- global exec sensor */

SEC("tp_btf/sched_process_exec")
int BPF_PROG(mool_exec, struct task_struct *p, pid_t old_pid,
	     struct linux_binprm *bprm)
{
	struct mool_event *ev;
	const char *filename;
	__u64 arg_start, arg_end, len;

	ev = reserve_event(MOOL_EV_EXEC);
	if (!ev)
		return 0;

	filename = BPF_CORE_READ(bprm, filename);
	bpf_probe_read_kernel_str(ev->path, sizeof(ev->path), filename);

	/*
	 * At sched_process_exec the new mm is live and argv sits as
	 * NUL-separated bytes in [arg_start, arg_end). One bounded copy;
	 * userspace splits on NUL. flags records how much was valid.
	 */
	arg_start = BPF_CORE_READ(p, mm, arg_start);
	arg_end = BPF_CORE_READ(p, mm, arg_end);
	len = arg_end - arg_start;
	if (len > sizeof(ev->args) - 1)
		len = sizeof(ev->args) - 1;
	if (len > 0 &&
	    !bpf_probe_read_user(ev->args, len, (void *)arg_start))
		ev->flags = len;

	bpf_ringbuf_submit(ev, 0);
	return 0;
}

/* ----------------------------------------------- opt-in file-open sensor */

SEC("lsm/file_open")
int BPF_PROG(mool_file_open, struct file *file)
{
	struct mool_event *ev;
	struct dedup_key dk = {};
	__u64 now, cgid;
	__u64 *last;
	umode_t mode;
	long n;

	/* Privacy gate first: not a Mool task scope -> not observed. */
	cgid = bpf_get_current_cgroup_id();
	if (!bpf_map_lookup_elem(&watched_cgroups, &cgid))
		return 0;

	mode = BPF_CORE_READ(file, f_inode, i_mode);
	if ((mode & S_IFMT) != S_IFREG)
		return 0;

	dk.cgid = cgid;
	dk.ino = BPF_CORE_READ(file, f_inode, i_ino);
	dk.acc = BPF_CORE_READ(file, f_flags) & O_ACCMODE;
	now = bpf_ktime_get_ns();
	last = bpf_map_lookup_elem(&file_dedup, &dk);
	if (last && now - *last < DEDUP_WINDOW_NS)
		return 0;
	bpf_map_update_elem(&file_dedup, &dk, &now, BPF_ANY);

	ev = reserve_event(MOOL_EV_FILE_OPEN);
	if (!ev)
		return 0;
	ev->flags = BPF_CORE_READ(file, f_flags);

	n = bpf_d_path(&file->f_path, ev->path, sizeof(ev->path));
	if (n < 0) {
		bpf_ringbuf_discard(ev, 0);
		return 0;
	}

	bpf_ringbuf_submit(ev, 0);
	return 0;   /* observe-only: never deny the open */
}
