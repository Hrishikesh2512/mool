# Mool - the zero-setup Arch dev OS

Mool is a daily-driver Linux distribution (Arch base) built so a developer can go
from a blank machine to writing code without a single setup expedition. You pick
your languages once; everything installs itself. A single `mool` command runs the
day-to-day chores. And underneath it is a *semantic intent* desktop: instead of
juggling windows, you state what you're trying to **do** and the workspace builds
itself around that.

Two ideas, one OS:

- **Zero setup for developers.** Choose stacks at install (or first boot) - C/C++,
  Python, Java, Rust, Go, Web, AI/ML, Game Dev, Android - and they're configured
  for you. IDEs, packages, snapshots, GitHub, and a local AI assistant are all one
  click or one command away. No `pacman` flags, no AUR rabbit holes, no
  `ssh-keygen` man pages.
- **A desktop addressed by meaning.** Press **Super+Space**, say `resume the
  billing bug`, and Mool reopens the terminal, editor, and files exactly where you
  left them - backed by an eBPF sensor mesh and a vector index that remembers what
  every task touched.

---

## The developer command center

One verb for the whole day. Run `mool` in any terminal:

| Command | What it does |
|---|---|
| `mool new <type> [name]` | Scaffold a ready-to-run project: `cpp`, `python`, `react`, `flask`, `fastapi`, `go`, `rust` (git-initialised, with the run commands printed). Or describe it in plain English: `mool new "a fastapi service with postgres"` and the local AI picks the stack |
| `mool stacks [install …]` | List or install language stacks (C/C++, Python, AI/ML, …) |
| `mool ides` | **IDE Center** - one-click VS Code, IntelliJ, PyCharm, Android Studio, Neovim |
| `mool pkgs [search]` | **Package Center** - search & install any software (official repos + AUR) |
| `mool monitor` | **System Monitor** - live CPU/RAM/GPU/Network/Docker/Battery dashboard |
| `mool ai <prompt>` | Local, private AI assistant (Ollama): ask, `explain <file>`, or `error` |
| `wtf` (in any shell) | Explain why your last command failed, on the local model. Unknown commands get a one-line AI suggestion |
| `mool git-setup` | Configure Git identity, generate an SSH key, log in to GitHub |
| `mool backup [desc]` | Take a named btrfs snapshot you can roll back to |
| `mool restore` | Roll back to a previous snapshot - graphically, no terminal |
| `mool update` | Upgrade the system (official repos + AUR) |
| `mool doctor [--explain]` | Health check: what's wrong and the exact command that fixes it. `--explain` adds a local-AI walkthrough of the issues |
| `mool clean` | Reclaim disk space (caches, orphans, journal) - safely |

Everything is also reachable from **Settings** (Super+,) and the shortcut
cheatsheet (Super+/).

## Local AI, woven in

The assistant is a system layer, not just one command, and it is **local and
private**: every prompt goes to a local Ollama model and nothing leaves the
machine. Ollama is delivered on demand (installed the first time you use AI), so
the base image stays small.

- **Ask, explain, fix:** `mool ai "..."`, `mool ai explain <file>`, or pipe a
  failing command into `mool ai error`.
- **In the shell:** `wtf` explains why your last command failed; an unknown
  command gets a one-line AI suggestion for what you probably meant.
- **In the HUD:** press **Super+Space** and start your input with `>`, for
  example `> kill whatever is using port 3000`. The model turns it into a shell
  command, shows it for confirmation, then runs it in a visible terminal.
- **Health checks:** `mool doctor --explain` walks through any issues in plain
  English.
- **Scaffolding:** `mool new "a react dashboard with charts"` picks the stack for
  you and adds a notes file with the extra packages that request implies.

Under the hood a single `mool-ailib` core handles the model, so every one of
these shares the same private, on-demand setup.

## First boot - the out-of-box experience

A freshly installed Mool walks you through setup once, then never nags:

1. **A 30-second tour** of the intent desktop.
2. **Pick your dev stacks** - a checklist; the selected languages install
   automatically (heavy ones like PyTorch and Android Studio are fetched on
   demand, the light ones are already baked in).
3. **Connect GitHub** - name/email, an ed25519 SSH key, and `gh auth login`, all
   in one flow.

Choices made during `mool-install` are carried through and pre-checked here.

## Build & boot it

See **[docs/GETTING-STARTED.md](docs/GETTING-STARTED.md)** to build the ISO from
Windows and boot it in a VM or from a USB stick. The developer workflow - every
`mool` command, the centers, the stacks, snapshots, and the AI assistant - is
documented in **[docs/DEVELOPER-GUIDE.md](docs/DEVELOPER-GUIDE.md)**.

## How it's put together

| Path | What |
|---|---|
| `desktop/bin/` | The Mool tools. `mool` (the command center dispatcher) and its `mool-new` / `mool-doctor` / `mool-clean` / `mool-backup` / `mool-ai` / `mool-stacks` / `mool-ides` / `mool-pkgs` / `mool-monitor` / `mool-snapshots` helpers; `mool-pkglib` (shared repo/AUR install logic, bootstraps **paru** on demand) and `mool-ailib` (shared local-AI core sourced by every AI feature); first-boot wizards `mool-devsetup` (stacks) and `mool-git-setup` (GitHub); plus the desktop shell: `mool-hud`, `mool-router`, `mool-launch`, `mool-settings`, `mool-keys`, and the rest |
| `installer/mool-install` | Guided installer: rsyncs the live system to a btrfs disk (snapper + snap-pac + grub-btrfs for automatic per-transaction snapshots), optional LUKS, captures the dev-stack pick |
| `iso/` + `build.sh` + `build.ps1` | archiso profile (UEFI/GRUB, `lsm=…,bpf` kernel line, autologin → Hyprland), package set (`packages.x86_64`), and the containerized build runner |
| `intentd/intentd.py` | The intent engine: grammar parser → vector search → action compiler → allowlisted executor |
| `moold/` | The eBPF sensor mesh (CO-RE `sched_process_exec` + cgroup-gated `lsm/file_open`) and the ring-buffer consumer that sessionizes, digests, and embeds spans |
| `units/` | systemd units: intentd socket activation and `mool-tasks.slice` - the cgroup that *is* the opt-in observation boundary |
| `docs/` | Getting-started, the developer guide, and `PHASE3.md` (kernel/sensor rationale) |

## Design decisions (locked)

1. **Zero-setup, hybrid delivery.** Light stacks are baked into the image so they
   install instantly; heavy ones (CUDA, PyTorch, Android Studio, IDEs) are fetched
   on demand. AUR access uses **paru**, built once the first time it's needed.
2. **Always recoverable.** The installed system is btrfs with snapper, and every
   `pacman` transaction is snapshotted automatically - a bad rolling-release
   update is one `mool restore` (or GRUB snapshot) away from undone.
3. **Opt-in observation.** Detailed VFS telemetry is captured only for tasks under
   `mool-tasks.slice`, enforced inside the BPF programs - not by userspace
   filtering. Unscoped activity is never observed.
4. **No generative LLM in the automatic loop; AI is local and opt-in.** Intent
   resolution is a deterministic grammar (`start|resume|gather|hold|release|status`)
   plus local embeddings, so it stays instant and private with no model in the
   path. Generative AI is a separate, explicitly-invoked layer (`mool ai`, the
   `wtf` shell helper, the `>` HUD command bar, `mool doctor --explain`,
   `mool new "..."`), it runs on a local Ollama model, and it is installed only
   when you first reach for it.

## Try the intent pipeline (any OS, dry-run)

```sh
python intentd/intentd.py seed-demo
python intentd/intentd.py --dry-run one "resume the billing proration bug"
```
