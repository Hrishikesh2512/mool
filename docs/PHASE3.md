# Mool — Phase 3: Kernel & Package Requirements (Arch base)

## 1. Kernel

Use `kernel/mool-bpf.config` as a merge fragment for a custom minimal build,
or run Arch's stock `linux` package (it already enables every flag in the
fragment). Hard requirements and why:

| Flag | Why Mool needs it |
|---|---|
| `CONFIG_DEBUG_INFO_BTF` | CO-RE: ship one compiled sensor object that relocates against any kernel; also required for fentry attach. |
| `CONFIG_BPF_LSM` + `bpf` in `CONFIG_LSM` | `lsm/file_open` is the cheapest reliable hook for "task X opened file Y" — fires once per open with the struct file in hand, unlike kprobes on `vfs_*` which are hot paths. |
| `CONFIG_CGROUP_BPF` + cgroup v2 | The attribution spine: `bpf_get_current_cgroup_id()` joins every kernel event to a systemd unit. Boot with `systemd.unified_cgroup_hierarchy=1` (default on current systemd). |
| `CONFIG_BPF_RINGBUF` (implied by ≥5.8 BPF) | Single MPSC ring buffer moold reads; replaces perf-buffer per-CPU complexity. |
| `CONFIG_FANOTIFY` | Degraded-mode file watcher when running under a kernel without LSM-BPF (e.g. inside some VMs). |

**LSM boot order:** if the installed kernel compiled `CONFIG_LSM` without
`bpf`, append `lsm=landlock,lockdown,yama,bpf` to the kernel cmdline — the
list is overridable at boot, no rebuild needed.

**Sysctls** (`/etc/sysctl.d/50-mool.conf`):

```ini
kernel.unprivileged_bpf_disabled = 2   # BPF is moold's, not the world's
kernel.bpf_stats_enabled = 1          # observe the observer: per-prog runtime cost
```

## 2. Opt-in enforcement at the kernel level

The privacy decision (observe only `mool-task-*` scopes) is enforced *inside*
the BPF programs, not in userspace filtering:

1. moold resolves `mool-tasks.slice`'s cgroup subtree on startup and on every
   `org.freedesktop.systemd1` `UnitNew`/`UnitRemoved` D-Bus signal.
2. Member cgroup ids go into a `BPF_MAP_TYPE_HASH` (`watched_cgroups`).
3. The `lsm/file_open` and vfs sensors do
   `bpf_map_lookup_elem(&watched_cgroups, &cgid)` as their **first**
   instruction sequence and bail on miss. Events from un-watched cgroups are
   never even copied to the ring buffer.
4. Only `tp/sched/sched_process_exec` runs globally (per the v1 decision),
   emitting just `{pid, comm, cgroup_id, filename}`.

## 3. Arch package manifest

### Install set (pacstrap)

```sh
pacstrap /mnt \
  base linux linux-firmware linux-headers \
  systemd-resolvconf polkit dbus-broker-units \
  clang llvm libbpf bpf pahole \
  python python-pip sqlite git \
  foot neovim \
  iwd sudo
```

Per package, the role it plays:

| Package | Role |
|---|---|
| `base linux linux-firmware` | minimal bootable Arch; stock kernel has all required flags |
| `linux-headers` | vmlinux BTF headers for compiling sensor objects on-host |
| `clang llvm` | BPF target compiler (`clang -target bpf -O2 -g`) |
| `libbpf` | CO-RE loader; moold links against it (or uses python bindings) |
| `bpf` | provides `bpftool` — skeleton generation (`bpftool gen skeleton`) and live introspection |
| `pahole` | BTF generation/inspection (dwarves) |
| `polkit` | mediates intentd's inhibitor-lock and logind verbs |
| `dbus-broker-units` | D-Bus; moold subscribes to systemd1 unit signals |
| `sqlite` | span store backing both daemons |
| `foot` / `neovim` | default `MOOL_TERMINAL` / `MOOL_EDITOR` actuation targets |

### Python environment (venv at `/usr/lib/mool/venv`, not system pip)

```sh
python -m venv /usr/lib/mool/venv
/usr/lib/mool/venv/bin/pip install \
  sentence-transformers \  # all-MiniLM-L6-v2, 384-dim, ~80MB, CPU-fast
  sqlite-vec \             # ANN virtual table; brute-force fallback works without it
  dbus-fast                # async D-Bus for the systemd1 signal subscription
```

`sentence-transformers` pulls torch (~2GB). If that offends the minimal-base
goal, swap to `onnxruntime` + a pre-exported MiniLM ONNX model (~90MB total);
the `Embedder` class is the single seam where that swap happens.

### moold development extras (not shipped in the image)

```sh
pacman -S bcc bcc-tools python-bcc   # rapid sensor prototyping before
                                     # rewriting hot sensors in libbpf CO-RE
```

## 4. moold service hardening sketch (system unit, Phase 2b)

```ini
[Service]
ExecStart=/usr/lib/mool/moold
# Starts as root only long enough for libbpf to load programs:
User=mool
AmbientCapabilities=CAP_BPF CAP_PERFMON CAP_DAC_READ_SEARCH
CapabilityBoundingSet=CAP_BPF CAP_PERFMON CAP_DAC_READ_SEARCH
NoNewPrivileges=yes
ProtectSystem=strict
StateDirectory=mool
MemoryDenyWriteExecute=yes
SystemCallFilter=@system-service bpf
```

`CAP_DAC_READ_SEARCH` is for resolving paths of files referenced in events;
moold never opens user files for content — digests are built from metadata
and the event stream only.
