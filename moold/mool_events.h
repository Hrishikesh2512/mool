/* SPDX-License-Identifier: GPL-2.0 */
/*
 * mool_events.h -- the wire format between mool_sensor.bpf.c and
 * mool_enricher.py. The Python side mirrors this struct with ctypes;
 * the static assert below is the tripwire if anyone reorders fields.
 */
#ifndef MOOL_EVENTS_H
#define MOOL_EVENTS_H

#define MOOL_COMM_LEN 16
#define MOOL_PATH_LEN 256
#define MOOL_ARGS_LEN 192

#define MOOL_EV_EXEC      1
#define MOOL_EV_FILE_OPEN 2

struct mool_event {
	__u64 ts_ns;                 /* CLOCK_MONOTONIC (bpf_ktime_get_ns) */
	__u64 cgroup_id;             /* kernfs id == st_ino of the cgroup dir */
	__u32 pid;                   /* tgid */
	__u32 type;                  /* MOOL_EV_* */
	__u32 flags;                 /* FILE_OPEN: file->f_flags
	                                EXEC: bytes used in args[] */
	char  comm[MOOL_COMM_LEN];
	char  path[MOOL_PATH_LEN];   /* EXEC: binary path; FILE_OPEN: d_path */
	char  args[MOOL_ARGS_LEN];   /* EXEC only: NUL-separated argv prefix */
};

_Static_assert(sizeof(struct mool_event) == 496,
	       "ABI drift: update MoolEvent in mool_enricher.py");

#endif /* MOOL_EVENTS_H */
