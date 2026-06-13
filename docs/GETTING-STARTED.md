# Mool OS — Build & Run Guide

From this Windows machine to a booted Mool desktop in three stages:
**build the ISO → boot it → run the demo loop.**

---

## Stage 0 — One-time prerequisite (do this first)

**Reboot Windows once.** The WSL2 Virtual Machine Platform component was
staged on 2026-06-12 and only activates on reboot. Until then WSL2 cannot
start and the build cannot run. (CPU virtualization is already enabled in
firmware — no BIOS changes needed.)

## Stage 1 — Build the ISO

After the reboot, open PowerShell in `C:\Projects\Personal\Mool` and run:

```powershell
.\resume-build.ps1
```

What it does, in order:

1. Registers the **Arch Linux WSL distro** (already downloaded; instant).
2. Initializes the pacman keyring inside it.
3. Runs `build.sh` as root with `MOOL_LITE=1`: stages the archiso profile
   to distro-local `/tmp`, injects the Mool daemons/scripts/units from this
   repo, creates the Python venv at `/usr/lib/mool/venv`, and runs
   `mkarchiso`. The full log tees to `out\build.log`.
4. Prints the ISO name, size, and **SHA256** when done.

- **Duration:** ~10–25 minutes (mirror-speed dependent).
- **Artifact:** `out\mool-YYYY.MM.DD-x86_64.iso` (~1.5–2 GB).
  There is no literal `mool.iso` — archiso versions the filename.
- **Full build** (real MiniLM embeddings instead of the hashing fallback,
  ~2.3 GB larger ISO): edit `resume-build.ps1` and change `MOOL_LITE=1`
  to `MOOL_LITE=0`, or run `build.sh` manually:

  ```powershell
  wsl -d archlinux -u root -- bash -c "MOOL_LITE=0 bash /tmp/build.sh /mnt/c/Projects/Personal/Mool"
  ```

- **If a build breaks halfway:** it is safe to just re-run
  `.\resume-build.ps1`; everything restages from scratch.
- **Cleanup later:** `wsl --unregister archlinux` removes the build distro
  entirely; delete `out\` for the artifacts.

## Stage 2 — Boot the ISO

The image is **UEFI-only** (no legacy BIOS boot). Windows 11 Home has no
Hyper-V Manager, so use one of these:

### Option A — VirtualBox (recommended for first boot)

1. Install VirtualBox (7.x) from virtualbox.org.
2. New VM → Type *Linux*, Version *Arch Linux (64-bit)*.
3. **Settings → System:**
   - Memory: **6–8 GB** (the live OS runs from RAM with a 2 GB cow overlay)
   - Processors: 2+
   - **Check "Enable EFI (special OSes only)" — mandatory.**
4. No hard disk needed (live session).
5. Settings → Storage → attach `out\mool-*.iso` to the optical drive.
6. Start. GRUB shows **"Mool OS — Semantic Intent Live"**, boots in 3 s.

Hyprland renders via software in a VM (`WLR_RENDERER_ALLOW_SOFTWARE=1` is
pre-set in the live user's profile) — expect a usable but not buttery
desktop. Real hardware is smooth.

### Option B — QEMU inside the build distro

```powershell
wsl -d archlinux -u root -- bash -c "pacman -S --noconfirm --needed qemu-desktop edk2-ovmf && qemu-system-x86_64 -enable-kvm -cpu host -m 6G -smp 2 -bios /usr/share/edk2/x64/OVMF.4m.fd -cdrom /mnt/c/Projects/Personal/Mool/out/mool-*.iso -display gtk"
```

(WSLg displays the QEMU window on your Windows desktop. `-enable-kvm`
works because WSL2 exposes nested virtualization on this CPU.)

### Option C — Real hardware (USB stick)

1. Get [Rufus](https://rufus.ie), select the ISO and the USB stick.
2. Partition scheme **GPT**, target **UEFI (non CSM)**; write in **DD mode**
   if Rufus asks.
3. In the target machine's firmware: **disable Secure Boot** (the image is
   not signed), boot from USB.

## Stage 3 — First session: the demo loop

The machine autologs in as `mool` on tty1 and starts Hyprland. The Waybar
center module reads `○ no task`. Now exercise every layer end to end:

| Step | Do | What proves what |
|---|---|---|
| 1 | **Super+Space**, type `start demo in ~` | HUD → intentd → systemd scope; a terminal opens; mool-router throws it onto a workspace named `demo`; bar shows `◉ demo · <1m` |
| 2 | In that terminal: `mkdir -p ~/scratch && cd ~/scratch; echo hi > notes.md; nvim notes.md` (edit, save, quit) | every file open is flowing through the eBPF `lsm/file_open` sensor, cgroup-gated |
| 3 | Close the terminal window (Super+Q), then `Super+Space` → `status` or check the bar | scope exits → moold seals the span: sessionize → digest → embed → `spans.db` |
| 4 | **Super+Space**, type `resume demo` (or just pick the listed span) | vector search resolves it; terminal + editor reopen at the right cwd/file |
| 5 | **Super+Space**, `hold awake 30m` → bar gains ☕; `release` drops it | systemd-inhibit actuation path |
| 6 | **Super+Enter** for a plain terminal; work in it; `resume demo` later finds **nothing** from it | the opt-in privacy boundary is real — unscoped activity is never observed |

HUD grammar: `start <slug> [in <path>]` · `resume <query>` ·
`gather <query>` · `hold awake <dur>` · `release` · `status`.

## Verifying the stack (in a terminal on the live system)

```bash
systemctl status moold-sensors-build   # BPF compiled on this boot (~5s, oneshot)
systemctl status moold                 # sensor daemon: active, dropped to 'moold'
sudo bpftool prog show | grep mool     # mool_exec + mool_file_open loaded
cat /sys/kernel/security/lsm           # must end with ...,bpf  (kernel param)
systemctl --user status mool-intentd.socket   # HUD backend, socket-activated
intentd one "status"                   # CLI path end to end
sudo journalctl -u moold -f            # watch spans seal in real time
sqlite3 /var/lib/mool/spans.db 'SELECT task, digest FROM spans;'
```

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `moold` failed, log says lsm attach error | `cat /sys/kernel/security/lsm` missing `bpf` → booted without the GRUB entry's `lsm=` param (custom boot?); use the default menu entry |
| `resume X` says "no confident match" | lite build uses keyword-hash embeddings — re-use words that actually occurred in the work, or use `gather` to browse; the full (`MOOL_LITE=0`) build matches much better |
| HUD opens but every intent fails | `systemctl --user start mool-intentd.socket`; check `journalctl --user -u mool-intentd` |
| Window didn't move to its task workspace | `pgrep -af mool-router`; restart with `mool-router &` and watch its stderr |
| Black screen in VirtualBox | EFI not enabled on the VM (step A-3), or give it more video memory (Display → 128 MB, 3D accel **off**) |
| Build fails in WSL with mount/permission errors | re-run; if persistent, check `out\build.log` — and confirm the build ran in the distro, not Git Bash |
| Full (`MOOL_LITE=0`) image: intents fail with `NumPy was built with baseline optimizations (X86_V2)` | the VM's vCPU hides modern instructions — launch QEMU with `-cpu host` (the doc's one-liner has it); in VirtualBox use the default (host passthrough). Real hardware newer than ~2009 is unaffected |
