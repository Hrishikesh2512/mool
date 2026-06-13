# Mool — a Semantic Intent OS

A non-traditional Linux distribution (Arch base) where the primary addressing
scheme is *meaning*, not file paths. Users state intents ("resume the billing
bug"); the OS compiles them into systemd transient units, and an eBPF sensor
mesh feeds a vector index so the machine remembers what every task touched.

## Layout

| Path | What |
|---|---|
| `intentd/intentd.py` | Phase 2a prototype: grammar parser → vector search → action compiler → allowlisted executor. Runs standalone (`one`) or as a socket-activated daemon (`serve`). |
| `moold/` | Phase 2b: `mool_sensor.bpf.c` (CO-RE sensors: global `tp_btf/sched_process_exec`, opt-in `lsm/file_open` gated by the watched-cgroup map) + `mool_enricher.py` (ring-buffer consumer, privilege drop to CAP_BPF+CAP_PERFMON, sessionizer → digest → vector store). Test offline with `--replay testdata/billing-session.jsonl`. |
| `packaging/sysusers.d/mool.conf` | The `mool` system user moold drops to. |
| `iso/` + `build.sh` + `build.ps1` | Phase 5: archiso profile (`mool`, UEFI/GRUB, `lsm=...,bpf` on the kernel line, autologin `mool`→Hyprland) and the containerized build runner. From Windows: `.\build.ps1` (or `-Lite` to skip torch). ISO lands in `out/`. |
| `desktop/` | Phase 4 visual layer: `hyprland.conf` (Super+Space HUD bind, named-workspace navigation, theming env, screenshot/lock binds), `waybar/` (bar config + styles, semantic task front and center plus network/bluetooth/audio vitals), `hypr/` (`hyprpaper`/`hyprlock`/`hypridle` — wallpaper, GDM-style lock screen, idle policy), `wallpaper/mool-wallpaper.svg` (default background, rasterized to `/usr/share/backgrounds/mool/mool.png` at build), `gtk/` (Adwaita-dark + Papirus + Cantarell, XDG user dirs), and `bin/` — `mool-hud` (wofi → intentd socket), `mool-router` (Hyprland openwindow → cgroup → named workspace), `mool-status` (Waybar JSON module). Install `bin/*` to `/usr/local/bin` with `chmod +x`. |
| `units/` | systemd user units: socket activation for intentd, and `mool-tasks.slice` — the cgroup subtree that *is* the opt-in observation boundary. |
| `kernel/mool-bpf.config` | Kconfig merge fragment for the eBPF/BTF/LSM/cgroup sensor mesh (stock Arch `linux` already satisfies it). |
| `docs/PHASE3.md` | Kernel flags rationale, sysctls, Arch package manifest, moold hardening sketch. |

## v1 design decisions (locked)

1. **Opt-in observation** — detailed VFS/net telemetry only for cgroups under
   `mool-tasks.slice`; enforced inside the BPF programs via a watched-cgroup
   map, not by userspace filtering. Global capture is exec events only.
2. **No generative LLM in the loop** — deterministic grammar
   (`start|resume|gather|hold|release|status`) + MiniLM embeddings for
   semantic resolution. Instant response; LLM is a later plugin.
3. **Strictly restorative actuation** — spawn terminals/editors, set cwds,
   hold inhibitor locks. The executor refuses any binary outside
   `{systemd-run, systemctl}` and any non-`--user` invocation.

## Build & run the OS

See **[docs/GETTING-STARTED.md](docs/GETTING-STARTED.md)**: reboot once
(WSL2 activation), `.\resume-build.ps1`, then boot `out\mool-*.iso` in
VirtualBox (EFI on) or from USB.

## Try the pipeline (any OS, dry-run)

```sh
python intentd/intentd.py seed-demo
python intentd/intentd.py --dry-run one "resume the billing proration bug"
```

## Next (Phase 2c)

Network endpoint sensing (cgroup `sock_ops` → span `endpoints`), editor
integration for file:line restore, and a C rewrite of the ring consumer
against `mool_sensor.skel.h` (drops the libffi W+X exception in
`moold.service`).
