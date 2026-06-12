#!/usr/bin/env python3
"""
mool_enricher.py -- moold's user-space half: the enricher daemon.

Lifecycle (kernel mode, requires root at start):
  1. load + attach mool_sensor.bpf.o via libbpf (ctypes)   [root]
  2. create the ring-buffer consumer (mmap survives drop)  [root]
  3. drop to user 'mool' keeping only CAP_BPF + CAP_PERFMON
  4. consume events forever: sessionize -> digest -> embed -> spans.db

Sessionization: every watched cgroup (the mool-tasks.slice subtree)
accumulates events into a SpanBuilder. A span closes when its scope's
cgroup directory disappears (systemd unit exited) or after IDLE_CLOSE_SECS
without events. Closed spans become natural-language digests pushed into
the Phase 2a VectorStore, where intentd's `resume`/`gather` find them.

Offline development mode (no kernel, any OS):
  mool_enricher.py --replay testdata/billing-session.jsonl
"""

import ctypes
import json
import os
import posixpath  # kernel paths are POSIX even when developing on Windows
import re
import signal
import socket
import sys
import time
from collections import Counter, deque
from ctypes import (CFUNCTYPE, Structure, byref, c_char, c_char_p,
                    c_int, c_long, c_size_t, c_ubyte, c_uint32, c_uint64,
                    c_void_p)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "intentd"))
from intentd import Embedder, Span, VectorStore  # noqa: E402

# ---------------------------------------------------------------- config

BPF_OBJ = os.environ.get("MOOL_BPF_OBJ",
                         str(Path(__file__).with_name("mool_sensor.bpf.o")))
MOOL_USER = os.environ.get("MOOL_USER", "mool")
STATE_DIR = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/mool"))

# mool-tasks.slice nests under mool.slice: systemd places "foo-bar.slice"
# inside "foo.slice" (dash-prefix nesting).
TASK_SLICE_GLOB = ("/sys/fs/cgroup/user.slice/user-*.slice/user@*.service"
                   "/mool.slice/mool-tasks.slice")
RESCAN_SECS = 2.0
IDLE_CLOSE_SECS = 180.0
POLL_TIMEOUT_MS = 200
EXEC_LOG_RETENTION_SECS = 7 * 86400

MOOL_EV_EXEC, MOOL_EV_FILE_OPEN = 1, 2
O_ACCMODE, O_WRONLY, O_RDWR = 0o3, 0o1, 0o2
CAP_PERFMON, CAP_BPF = 38, 39

# Paths that are mechanism, not meaning: never sessionized.
NOISE_PREFIXES = ("/proc/", "/sys/", "/dev/", "/run/", "/usr/",
                  "/etc/", "/var/cache/", "/var/lib/", "/nix/store/")
NOISE_SUFFIXES = (".so", ".pyc", ".lock", ".cache", ".swp")
INTERPRETERS = {"python", "python3", "node", "ruby", "perl",
                "sh", "bash", "zsh", "env"}


def log(msg):
    print(f"moold: {msg}", file=sys.stderr, flush=True)


def interesting_path(p):
    return (p.startswith("/") and not p.startswith(NOISE_PREFIXES)
            and not p.endswith(NOISE_SUFFIXES))


# ------------------------------------------------------------- event ABI

class MoolEvent(Structure):
    """ctypes mirror of struct mool_event (mool_events.h)."""
    _fields_ = [
        ("ts_ns", c_uint64),
        ("cgroup_id", c_uint64),
        ("pid", c_uint32),
        ("type", c_uint32),
        ("flags", c_uint32),
        ("comm", c_char * 16),
        ("path", c_char * 256),
        ("args", c_ubyte * 192),   # raw: must keep interior NULs
    ]


assert ctypes.sizeof(MoolEvent) == 496, "ABI drift vs mool_events.h"


# ------------------------------------------------------- libbpf (ctypes)

class Sensor:
    """Owns the BPF object: load, attach, map access, ring buffer."""

    RING_CB = CFUNCTYPE(c_int, c_void_p, c_void_p, c_size_t)

    def __init__(self, obj_path):
        # Pre-5.11 kernels charge BPF memory to RLIMIT_MEMLOCK. On newer
        # kernels BPF is memcg-accounted and this is unnecessary, so a
        # refusal (e.g. CAP_SYS_RESOURCE filtered by the unit) is not fatal.
        import resource
        try:
            resource.setrlimit(resource.RLIMIT_MEMLOCK,
                               (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
        except (ValueError, OSError) as e:
            log(f"setrlimit(MEMLOCK) refused ({e}); relying on memcg accounting")

        for so in ("libbpf.so.1", "libbpf.so"):
            try:
                self.lib = ctypes.CDLL(so, use_errno=True)
                break
            except OSError:
                continue
        else:
            raise RuntimeError("libbpf not found (pacman -S libbpf)")
        self._declare(self.lib)

        self.obj = self.lib.bpf_object__open_file(obj_path.encode(), None)
        if not self.obj:
            raise OSError(ctypes.get_errno(), f"open {obj_path}")
        if self.lib.bpf_object__load(self.obj) != 0:
            raise OSError(ctypes.get_errno(), "bpf_object__load (verifier?)")

        self.links = []
        prog = c_void_p(None)
        while True:
            prog = c_void_p(self.lib.bpf_object__next_program(self.obj, prog))
            if not prog:
                break
            name = self.lib.bpf_program__name(prog).decode()
            link = self.lib.bpf_program__attach(prog)
            if not link:
                raise OSError(ctypes.get_errno(), f"attach {name}")
            self.links.append(link)
            log(f"attached {name}")

        self.watched_fd = self._map_fd(b"watched_cgroups")
        self.events_fd = self._map_fd(b"events")
        self.dropped_fd = self._map_fd(b"dropped")
        self.rb = None
        self._cb = None   # CFUNCTYPE must outlive the ring buffer (GC!)

    @staticmethod
    def _declare(L):
        L.bpf_object__open_file.restype = c_void_p
        L.bpf_object__open_file.argtypes = [c_char_p, c_void_p]
        L.bpf_object__load.argtypes = [c_void_p]
        L.bpf_object__next_program.restype = c_void_p
        L.bpf_object__next_program.argtypes = [c_void_p, c_void_p]
        L.bpf_program__name.restype = c_char_p
        L.bpf_program__name.argtypes = [c_void_p]
        L.bpf_program__attach.restype = c_void_p
        L.bpf_program__attach.argtypes = [c_void_p]
        L.bpf_object__find_map_by_name.restype = c_void_p
        L.bpf_object__find_map_by_name.argtypes = [c_void_p, c_char_p]
        L.bpf_map__fd.restype = c_int
        L.bpf_map__fd.argtypes = [c_void_p]
        L.bpf_map_update_elem.restype = c_int
        L.bpf_map_update_elem.argtypes = [c_int, c_void_p, c_void_p, c_uint64]
        L.bpf_map_delete_elem.restype = c_int
        L.bpf_map_delete_elem.argtypes = [c_int, c_void_p]
        L.bpf_map_lookup_elem.restype = c_int
        L.bpf_map_lookup_elem.argtypes = [c_int, c_void_p, c_void_p]
        L.ring_buffer__new.restype = c_void_p
        L.ring_buffer__new.argtypes = [c_int, Sensor.RING_CB, c_void_p, c_void_p]
        L.ring_buffer__poll.restype = c_int
        L.ring_buffer__poll.argtypes = [c_void_p, c_int]

    def _map_fd(self, name):
        m = self.lib.bpf_object__find_map_by_name(self.obj, name)
        if not m:
            raise RuntimeError(f"map {name!r} missing from object")
        return self.lib.bpf_map__fd(m)

    def watch(self, cgid):
        key, one = c_uint64(cgid), c_ubyte(1)
        if self.lib.bpf_map_update_elem(self.watched_fd, byref(key),
                                        byref(one), 0) != 0:
            raise OSError(ctypes.get_errno(), "watched_cgroups update")

    def unwatch(self, cgid):
        key = c_uint64(cgid)
        self.lib.bpf_map_delete_elem(self.watched_fd, byref(key))

    def open_ringbuf(self, py_callback):
        self._cb = self.RING_CB(py_callback)
        self.rb = self.lib.ring_buffer__new(self.events_fd, self._cb,
                                            None, None)
        if not self.rb:
            raise OSError(ctypes.get_errno(), "ring_buffer__new")

    def poll(self, timeout_ms):
        return self.lib.ring_buffer__poll(self.rb, timeout_ms)

    def drop_count(self):
        zero, val = c_uint32(0), c_uint64(0)
        self.lib.bpf_map_lookup_elem(self.dropped_fd, byref(zero), byref(val))
        return val.value


# ------------------------------------------------------- privilege drop

def drop_privileges(username):
    """root -> username, retaining exactly CAP_BPF + CAP_PERFMON."""
    if os.geteuid() != 0:
        log("not root; assuming systemd already scoped our capabilities")
        return
    import platform
    import pwd
    pw = pwd.getpwnam(username)
    libc = ctypes.CDLL("libc.so.6", use_errno=True)

    PR_SET_KEEPCAPS = 8
    libc.prctl(PR_SET_KEEPCAPS, 1, 0, 0, 0)
    os.setgroups([])
    os.setgid(pw.pw_gid)
    os.setuid(pw.pw_uid)

    # setuid cleared the effective set; re-raise only what moold needs
    # (map updates + ringbuf) and drop everything else from permitted.
    class CapHeader(Structure):
        _fields_ = [("version", c_uint32), ("pid", c_int)]

    class CapData(Structure):
        _fields_ = [("effective", c_uint32), ("permitted", c_uint32),
                    ("inheritable", c_uint32)]

    hdr = CapHeader(0x20080522, 0)            # _LINUX_CAPABILITY_VERSION_3
    data = (CapData * 2)()
    keep_hi = (1 << (CAP_BPF - 32)) | (1 << (CAP_PERFMON - 32))
    data[1].effective = data[1].permitted = keep_hi
    nr_capset = {"x86_64": 126, "aarch64": 91}[platform.machine()]
    libc.syscall.restype = c_long
    if libc.syscall(nr_capset, byref(hdr), data) != 0:
        raise OSError(ctypes.get_errno(), "capset")
    libc.prctl(PR_SET_KEEPCAPS, 0, 0, 0, 0)
    log(f"dropped to {username} (uid {pw.pw_uid}), caps: CAP_BPF CAP_PERFMON")


def sd_notify(state):
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.sendto(state.encode(), addr)


# ------------------------------------------------------- cgroup watcher

class CgroupWatcher:
    """Tracks the mool-tasks.slice subtree. cgroup id == st_ino of the
    cgroup directory on cgroup2, so a stat() is all the resolution we need.
    Polling at 2s is fine: a scope's first events sit in the ring buffer /
    span builder far longer than that."""

    def __init__(self):
        self.live = {}   # cgid -> task unit name ("mool-task-billing")

    @staticmethod
    def _unit_of(rel):
        top = rel.split(os.sep)[0]
        if not top.startswith("mool-task-"):
            return None
        return re.sub(r"\.(service|scope)$", "", top)

    def rescan(self):
        import glob
        found = {}
        for slice_dir in glob.glob(TASK_SLICE_GLOB):
            for root, dirs, _files in os.walk(slice_dir):
                for d in dirs:
                    full = os.path.join(root, d)
                    unit = self._unit_of(os.path.relpath(full, slice_dir))
                    if not unit:
                        continue
                    try:
                        found[os.stat(full).st_ino] = unit
                    except OSError:
                        continue   # scope raced away mid-walk
        added = {cg: u for cg, u in found.items() if cg not in self.live}
        removed = {cg: u for cg, u in self.live.items() if cg not in found}
        # Mutate in place: the Enricher aliases this dict (watched=watcher.live),
        # so rebinding it would leave the Enricher reading a stale snapshot.
        self.live.clear()
        self.live.update(found)
        return added, removed


# -------------------------------------------------------- sessionization

class SpanBuilder:
    """Aggregates one watched cgroup's events into an activity span."""

    def __init__(self, cgid, unit, first_ts):
        self.cgid, self.unit = cgid, unit
        self.first_ts = self.last_ts = first_ts
        self.programs = Counter()
        self.reads = Counter()
        self.writes = Counter()

    def note_exec(self, ts, comm, path, argv):
        self.last_ts = max(self.last_ts, ts)
        name = posixpath.basename(argv[0]) if argv else (
            comm or posixpath.basename(path))
        # "python -m pytest" is about pytest, not python
        if name in INTERPRETERS and len(argv) > 1:
            for tok in argv[1:]:
                if not tok.startswith("-"):
                    name = posixpath.basename(tok)
                    break
        self.programs[name] += 1

    def note_open(self, ts, path, f_flags):
        if not interesting_path(path):
            return
        self.last_ts = max(self.last_ts, ts)
        if f_flags & O_ACCMODE in (O_WRONLY, O_RDWR):
            self.writes[path] += 1
        else:
            self.reads[path] += 1

    # -- digest construction ----------------------------------------------

    @staticmethod
    def _tilde(p):
        return re.sub(r"^/home/[^/]+", "~", p)

    @staticmethod
    def _join(names):
        if len(names) <= 1:
            return "".join(names)
        return ", ".join(names[:-1]) + " and " + names[-1]

    def _infer_cwd(self):
        cand = list(self.writes) or list(self.reads)
        home = [p for p in cand if p.startswith("/home/")]
        base = home or cand
        if not base:
            return None
        if len(set(base)) == 1:
            return posixpath.dirname(base[0])
        return posixpath.commonpath(base)

    @staticmethod
    def _git_branch(cwd):
        try:
            head = Path(cwd, ".git", "HEAD").read_text().strip()
            return head.split("/")[-1] if head.startswith("ref:") else head[:12]
        except OSError:
            return None

    def build(self):
        """-> (Span, digest) or None if the scope did nothing worth keeping."""
        if not (self.programs or self.reads or self.writes):
            return None
        t0 = time.strftime("%H:%M", time.localtime(self.first_ts))
        t1 = time.strftime("%H:%M", time.localtime(self.last_ts))
        cwd = self._infer_cwd() or "/"
        branch = self._git_branch(cwd) if cwd != "/" else None

        def rel(p):
            return (posixpath.relpath(p, cwd)
                    if p.startswith(cwd + "/") else self._tilde(p))

        edited = [p for p, _ in self.writes.most_common(4)]
        read_only = [p for p in self.reads if p not in self.writes]

        parts = [f"From {t0} to {t1}, processes in {self.unit}"]
        if self.programs:
            parts.append(
                " ran " + self._join([n for n, _ in self.programs.most_common(5)]))
        if edited:
            parts.append("; edited " + self._join([rel(p) for p in edited]))
            extra = len(self.writes) - len(edited)
            if extra:
                parts.append(f" and {extra} more")
        if read_only:
            shown = [rel(p) for p in read_only[:3]]
            parts.append("; read " + self._join(shown))
            if len(read_only) > 3:
                parts.append(f" and {len(read_only) - 3} other files")
        if cwd != "/":
            parts.append(f"; working tree {self._tilde(cwd)}")
        if branch:
            parts.append(f" (branch {branch})")
        digest = "".join(parts) + "."

        files = ([{"path": rel(p)} for p in edited]
                 + [{"path": rel(p)} for p in read_only[:8]])
        span = Span(id=None, task=self.unit, digest=digest, cwd=cwd,
                    branch=branch, started_at=self.first_ts,
                    ended_at=self.last_ts, files=files, endpoints=[])
        return span, digest


# -------------------------------------------------------------- enricher

class Enricher:
    def __init__(self, watched):
        self.watched = watched          # cgid -> unit (shared with watcher)
        self.pending = deque()          # raw MoolEvents from the ring cb
        self.builders = {}              # cgid -> SpanBuilder
        self.exec_batch = []            # ambient exec rows
        self.wall_off = time.time() - time.monotonic()
        self.store = None
        self.embedder = Embedder()

    def open_store(self):
        """Called after the privilege drop so spans.db is owned by mool."""
        self.store = VectorStore()
        self.store.db.execute(
            "CREATE TABLE IF NOT EXISTS exec_log "
            "(ts REAL, pid INTEGER, comm TEXT, path TEXT, argv TEXT)")
        self.store.db.execute(
            "DELETE FROM exec_log WHERE ts < ?",
            (time.time() - EXEC_LOG_RETENTION_SECS,))
        self.store.db.commit()

    # -- ring buffer ingress ------------------------------------------------

    def on_sample(self, _ctx, data, size):
        if size >= ctypes.sizeof(MoolEvent):
            self.pending.append(MoolEvent.from_buffer_copy(
                ctypes.string_at(data, ctypes.sizeof(MoolEvent))))
        return 0

    def drain(self):
        while self.pending:
            ev = self.pending.popleft()
            ts = self.wall_off + ev.ts_ns / 1e9
            if ev.type == MOOL_EV_EXEC:
                raw = bytes(ev.args)[:ev.flags]
                argv = [a.decode("utf-8", "replace")
                        for a in raw.split(b"\0") if a]
                self.handle_exec(ts, ev.cgroup_id, ev.pid,
                                 ev.comm.decode("utf-8", "replace"),
                                 ev.path.decode("utf-8", "replace"), argv)
            elif ev.type == MOOL_EV_FILE_OPEN:
                self.handle_open(ts, ev.cgroup_id,
                                 ev.path.decode("utf-8", "replace"), ev.flags)

    # -- normalized handlers (shared by kernel and replay paths) ------------

    def handle_exec(self, ts, cgid, pid, comm, path, argv):
        unit = self.watched.get(cgid)
        if unit:
            self._builder(cgid, unit, ts).note_exec(ts, comm, path, argv)
        else:
            self.exec_batch.append((ts, pid, comm, path, " ".join(argv)))

    def handle_open(self, ts, cgid, path, f_flags):
        unit = self.watched.get(cgid)
        if unit:   # kernel already filtered; guard the rescan race anyway
            self._builder(cgid, unit, ts).note_open(ts, path, f_flags)

    def _builder(self, cgid, unit, ts):
        if cgid not in self.builders:
            self.builders[cgid] = SpanBuilder(cgid, unit, ts)
        return self.builders[cgid]

    # -- span lifecycle ------------------------------------------------------

    def close_span(self, cgid, reason):
        builder = self.builders.pop(cgid, None)
        if not builder:
            return
        built = builder.build()
        if not built:
            log(f"{builder.unit}: empty span discarded ({reason})")
            return
        span, digest = built
        self.store.add_span(span, self.embedder.encode(digest))
        log(f"{builder.unit}: span stored ({reason}): {digest}")

    def close_idle(self, now):
        for cgid in [cg for cg, b in self.builders.items()
                     if now - b.last_ts > IDLE_CLOSE_SECS]:
            self.close_span(cgid, "idle timeout")

    def flush(self):
        if self.exec_batch:
            self.store.db.executemany(
                "INSERT INTO exec_log VALUES (?,?,?,?,?)", self.exec_batch)
            self.store.db.commit()
            self.exec_batch.clear()

    def flush_all(self, reason):
        for cgid in list(self.builders):
            self.close_span(cgid, reason)
        self.flush()


# ------------------------------------------------------------ main loops

def run_kernel_mode():
    if os.geteuid() != 0:
        log("warning: not root; BPF load will likely fail")
    sensor = Sensor(BPF_OBJ)
    watcher = CgroupWatcher()
    enricher = Enricher(watched=watcher.live)
    sensor.open_ringbuf(enricher.on_sample)

    # State dir must be writable by the unprivileged identity we become.
    if os.geteuid() == 0:
        import pwd
        pw = pwd.getpwnam(MOOL_USER)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        os.chown(STATE_DIR, pw.pw_uid, pw.pw_gid)
        os.chmod(STATE_DIR, 0o2770)   # setgid: spans.db group-readable
    drop_privileges(MOOL_USER)
    os.umask(0o007)
    enricher.open_store()

    running = {"on": True}
    signal.signal(signal.SIGTERM, lambda *_: running.update(on=False))
    signal.signal(signal.SIGINT, lambda *_: running.update(on=False))
    sd_notify("READY=1")
    log("sensor mesh live")

    last_rescan = 0.0
    while running["on"]:
        now = time.time()
        if now - last_rescan >= RESCAN_SECS:
            added, removed = watcher.rescan()
            for cgid, unit in added.items():
                sensor.watch(cgid)
                log(f"watching {unit} (cgid {cgid})")
            for cgid, unit in removed.items():
                sensor.unwatch(cgid)
                enricher.close_span(cgid, "scope exited")
            last_rescan = now

        n = sensor.poll(POLL_TIMEOUT_MS)
        if n < 0 and n != -4:   # -EINTR is fine (signals)
            log(f"ring_buffer__poll error {n}")
            break
        enricher.drain()
        enricher.close_idle(time.time())
        enricher.flush()

    sd_notify("STOPPING=1")
    enricher.flush_all("shutdown")
    log(f"shutdown; ring buffer drops: {sensor.drop_count()}")


def run_replay(path):
    """Feed synthetic events through the identical sessionization path.
    Event lines: register / exec / open / exit (see testdata/)."""
    enricher = Enricher(watched={})
    enricher.open_store()
    base = time.time() - 2700
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        d = json.loads(line)
        ts = base + d.get("ts_off", 0)
        if d["type"] == "register":
            enricher.watched[d["cgid"]] = d["unit"]
        elif d["type"] == "exec":
            enricher.handle_exec(ts, d["cgid"], d.get("pid", 0),
                                 d.get("comm", ""), d.get("path", ""),
                                 d.get("argv", []))
        elif d["type"] == "open":
            flags = O_WRONLY if d.get("mode", "r") in ("w", "rw") else 0
            enricher.handle_open(ts, d["cgid"], d["path"], flags)
        elif d["type"] == "exit":
            enricher.close_span(d["cgid"], "scope exited (replay)")
    enricher.flush_all("replay end")


def main(argv=None):
    args = list(argv if argv is not None else sys.argv[1:])
    if args[:1] == ["--replay"]:
        if len(args) != 2:
            print("usage: mool_enricher.py --replay <events.jsonl>",
                  file=sys.stderr)
            return 2
        run_replay(args[1])
        return 0
    run_kernel_mode()
    return 0


if __name__ == "__main__":
    sys.exit(main())
