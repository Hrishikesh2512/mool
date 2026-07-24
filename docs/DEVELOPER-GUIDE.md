# Mool Developer Guide

Everything a developer needs to be productive on Mool. The whole philosophy is
**zero setup**: pick your stacks, then use one `mool` command for the rest. Nothing
here requires memorising `pacman` flags or editing config files by hand.

- [The `mool` command](#the-mool-command)
- [Installing language stacks](#installing-language-stacks)
- [Generating projects](#generating-projects)
- [IDE Center](#ide-center)
- [Package Center](#package-center)
- [System Monitor](#system-monitor)
- [AI on Mool](#ai-on-mool)
- [Git & GitHub](#git--github)
- [Snapshots & rollback](#snapshots--rollback)
- [Keeping the system healthy](#keeping-the-system-healthy)
- [Troubleshooting](#troubleshooting)

---

## The `mool` command

`mool` is the front door to the whole developer toolkit. Run it with no arguments
for the full list:

```
mool new <type> [name]   Scaffold a project
mool stacks [install …]  List or install developer stacks
mool ides                IDE Center - one-click editor/IDE installs
mool pkgs [search]       Package Center - search & install software
mool monitor             System Monitor dashboard
mool ai [prompt]         Local AI assistant
mool git-setup           Configure Git identity, SSH key, GitHub login
mool backup [desc]       Take a named snapshot
mool restore             Roll back to a previous snapshot
mool update              Upgrade the system (repos + AUR)
mool doctor [--explain]  Health check + suggested fixes (--explain: AI walkthrough)
mool clean               Reclaim disk space
```

Every one of these is also a tile in **Settings** (Super+,), and they're listed in
the keyboard cheatsheet (Super+/).

## Installing language stacks

A *stack* is a language plus its essential tooling, installed and configured in one
step. Pick them in the **first-boot wizard**, in **Settings → Developer setup**, or
from the terminal:

```bash
mool stacks            # list everything available
mool stacks install python rust ai
```

| Stack | Installs |
|---|---|
| `cpp` | GCC, Clang, GDB, CMake, Make, Ninja, Meson |
| `python` | Python, pip, venv, pipx, IPython |
| `java` | OpenJDK, Maven, Gradle |
| `rust` | rustc, cargo, rust-analyzer |
| `go` | Go toolchain, gopls |
| `web` | Node.js, npm, TypeScript |
| `aiml` | PyTorch, Jupyter, NumPy/Pandas/scikit-learn (+ CUDA on NVIDIA) |
| `gamedev` | Godot, SDL2, SFML |
| `android` | Android Studio, SDK, platform-tools |
| `ai` | Ollama + a local model, wired up for `mool ai` |

Light stacks are already in the image, so installing them is near-instant. Heavy
ones download on demand. Anything from the AUR pulls in **paru**, which Mool builds
automatically the first time it's needed - you never set up an AUR helper yourself.

## Generating projects

`mool new` scaffolds a complete, runnable project and git-initialises it:

```bash
mool new cpp hello        # CMake project + src/main.cpp
mool new python myapp     # venv + src/main.py + pyproject.toml
mool new react webapp     # Vite + React
mool new flask api        # Flask app + templates + venv
mool new fastapi api      # FastAPI + uvicorn + venv
mool new go service       # go.mod + main.go
mool new rust cli         # cargo new
```

It prints the two or three commands to run the project. It will never overwrite a
non-empty directory.

You can also describe what you want in plain English instead of naming a type:

```bash
mool new "a fastapi service with postgres and auth"
```

The local model maps the request to the closest stack and a project name, shows
you its interpretation to confirm, then scaffolds with the same trusted templates
(the AI never writes your build files). It also drops a `MOOL-NOTES.md` listing
the extra libraries that request implies and how to add them. This needs the local
AI set up; if it isn't, `mool new` tells you to run `mool ai` once. See
[AI on Mool](#ai-on-mool).

## IDE Center

`mool ides` (or **Settings → IDE Center**) opens a checklist of editors and IDEs.
Tick the ones you want and they install - repo apps via pacman, AUR apps (PyCharm,
Android Studio) via paru - in a terminal you can watch. Already-installed IDEs are
marked.

Covered: **Visual Studio Code, Neovim, IntelliJ IDEA, PyCharm, Android Studio.**

## Package Center

`mool pkgs` (or **Settings → Package Center**) is search-driven software install.
Type a name - `blender`, `obsidian`, `discord` - pick the result, and it installs.
It searches the official repos and, when paru is present, the AUR too.

```bash
mool pkgs blender   # pre-fill the search
```

## System Monitor

`mool monitor` (or **Settings → System Monitor**) is a single dashboard for the six
things worth watching: **CPU, RAM, GPU, Network, Docker, Battery** - refreshing in
place. Ctrl-C to quit. No dependencies of its own; GPU stats use `nvidia-smi` on
NVIDIA or sysfs on AMD.

## AI on Mool

AI is a **local, private** layer, not just one command: every prompt goes to a
local [Ollama] model and nothing leaves the machine. It runs on demand, so the
base image stays small. Install it as the `ai` stack (`mool stacks install ai`),
or just use any AI feature and it offers to set itself up the first time. Pick a
model with `MOOL_AI_MODEL` (default `llama3.2`). A single shared core
(`mool-ailib`) backs everything below.

### The `mool ai` command

```bash
mool ai "how do I squash the last 3 git commits"
mool ai explain src/parser.py            # explain a file
some-build-command 2>&1 | mool ai error  # explain why it failed
mool ai error -- cargo build             # run a command and explain its error
```

### `wtf` and unknown commands (in any shell)

Every interactive terminal gains two helpers, so AI is there without your having
to reach for it:

```bash
wtf              # explain why the LAST command failed, and how to fix it
wtf <command>    # explain a specific command
```

`wtf` explains from the command and its exit status; it does not re-run the
command. When you type a command that does not exist, Mool prints a one-line AI
suggestion for what you probably meant (only once the model is set up, so a typo
never triggers a download).

### The `>` command bar (Super+Space)

Open the HUD with **Super+Space** and start your input with `>`:

```
> kill whatever is using port 3000
> make a new git branch from the current one called release
```

The model turns the request into a shell command, the HUD shows it for
confirmation, and it runs in a visible terminal that pauses before executing (so
you always get a look, and a Ctrl-C escape) and stays open with the output.

### AI health walkthrough

```bash
mool doctor --explain
```

Runs the normal health check, then has the local model walk through each issue it
found (most serious first) with the likely cause and the exact fix. It only
explains; it never changes anything.

### Natural-language project scaffolding

`mool new "<describe what you want>"` resolves your request to a stack and
scaffolds it. See [Generating projects](#generating-projects).

## Git & GitHub

On first boot the **GitHub wizard** runs automatically; re-run it any time with
`mool git-setup` (or **Settings → GitHub & Git**). It:

1. Sets your Git name/email and sane defaults (`init.defaultBranch=main`).
2. Generates an ed25519 SSH key if you don't have one, and shows it to copy.
3. Logs you into GitHub with `gh auth login`, which can upload that key and wire up
   git credentials for you.

After that, `git push` and `gh` just work.

## Snapshots & rollback

The installed system is **btrfs with snapper**, and *every* `pacman` transaction is
snapshotted automatically (snap-pac). So a bad update is always recoverable.

```bash
mool backup "before trying the nvidia beta"   # named manual snapshot
mool restore                                   # pick a snapshot, roll back, reboot
```

`mool restore` (or **Settings → Restore snapshot**) lists snapshots newest-first and
rolls back the one you choose. You can also pick a snapshot from the **GRUB
"snapshots" submenu** at boot if the system won't start. Your files in `/home` are
on a separate subvolume and are never touched by a root rollback.

## Keeping the system healthy

```bash
mool update            # upgrade everything (repos + AUR), auto-snapshotted first
mool doctor            # report disk, failed units, pending updates, orphans, docker
mool doctor --explain  # the same report, plus a local-AI walkthrough of the issues
mool clean             # trim package caches (keeps 2 versions), orphans, journal, docker
```

`mool doctor` exits non-zero if anything is wrong and prints the exact fix for each
finding, so it's also handy in scripts. Its default output never changes, so the
`--explain` walkthrough is strictly opt-in.

## Troubleshooting

| Symptom | Fix |
|---|---|
| A stack install warns that some packages "failed (check names)" | The package isn't in the repos under that name on your mirror; run `mool pkgs <name>` to find the right one. Other packages in the stack still installed |
| `mool ai` says Ollama isn't installed | Say yes to the install prompt, or run `mool stacks install ai`; first use downloads the model (one time) |
| AUR install hangs at "Bootstrapping paru" | It's cloning and building `paru-bin` once; needs network and a few minutes. After that it's instant |
| `mool restore` says snapshots aren't configured | You're on the live USB, which has nothing to roll back to. Snapshots exist only after `mool-install` puts Mool on a disk |
| `git push` asks for a password | Run `mool git-setup` and complete the GitHub login step; it switches you to SSH and uploads your key |
| Disk filling up | `mool clean`; check the biggest offenders with `mool doctor` |
| An update broke something | Reboot, pick a pre-update entry from the GRUB **snapshots** submenu, then `mool restore` to make it permanent |

For building and booting the OS itself, see **[GETTING-STARTED.md](GETTING-STARTED.md)**.

[Ollama]: https://ollama.com
