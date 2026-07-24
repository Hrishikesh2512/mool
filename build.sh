#!/usr/bin/env bash
#
# Mool OS ISO builder. Must run as root in an Arch Linux userspace.
# From Windows, use build.ps1 (wraps this in an archlinux container):
#
#   docker run --privileged --rm -v "${PWD}:/mool" archlinux:latest \
#     bash -c "sed 's/\r$//' /mool/build.sh > /tmp/b.sh && bash /tmp/b.sh /mool"
#
# Env knobs:
#   MOOL_LITE=1   skip sentence-transformers/torch (~2.3GB smaller ISO;
#                 the Embedder's deterministic hashing fallback still works)
#   MOOL_WORK=    scratch dir (default /tmp/mool-build -- keep it OFF any
#                 Windows-mounted path: squashfs + 9p/NTFS do not mix)
#
set -euo pipefail

die() { echo "build.sh: error: $*" >&2; exit 1; }
say() { echo -e "\n>> $*"; }

REPO="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
WORK="${MOOL_WORK:-/tmp/mool-build}"
LITE="${MOOL_LITE:-0}"
# Created at its FINAL path so shebangs/prefix are correct on the ISO.
# Container and ISO pull python from the same repo snapshot, so the
# interpreter the venv symlinks resolves identically at runtime.
VENV=/usr/lib/mool/venv

[[ $EUID -eq 0 ]] || die "must run as root (a container is fine)"
[[ -f /etc/arch-release ]] || die "needs an Arch userspace; see header"
[[ -d $REPO/iso ]] || die "Mool repo not found at $REPO"

say "[1/6] build dependencies"
pacman -Syu --noconfirm --needed archiso grub python git librsvg

say "[2/6] staging profile (repo is the single source of truth)"
rm -rf "$WORK"
mkdir -p "$WORK"
cp -r "$REPO/iso" "$WORK/profile"
AIR="$WORK/profile/airootfs"

# Bake a working mirrorlist into the image. pacman-mirrorlist ships every
# server commented out, so without this the live (and freshly installed)
# system has "no servers configured for repository" and every pacman /
# mool-stacks / mool-pkgs / mool update fails. The build container just ran
# pacman -Syu, so its mirrorlist is known-good -- copy that. mool-install
# still enables reflector.timer to re-rank by speed on the installed box.
install -Dm644 /etc/pacman.d/mirrorlist "$AIR/etc/pacman.d/mirrorlist"
grep -q '^Server' "$AIR/etc/pacman.d/mirrorlist" \
    || die "build host has no active pacman mirrors to bake into the ISO"

install -Dm644 "$REPO/intentd/intentd.py" "$AIR/usr/lib/mool/intentd/intentd.py"
mkdir -p "$AIR/usr/lib/mool/moold"
cp "$REPO"/moold/mool_enricher.py "$REPO"/moold/mool_sensor.bpf.c \
   "$REPO"/moold/mool_events.h "$REPO"/moold/Makefile \
   "$AIR/usr/lib/mool/moold/"
cp -r "$REPO/moold/testdata" "$AIR/usr/lib/mool/moold/"

for s in mool-hud mool-router mool-status mool-launch mool-keys mool-power \
         mool-osd mool-settings mool-wallpaper mool-wifi mool-showdesktop \
         mool-minimize mool-minimized mool-persist mool-firstboot-tz \
         mool-welcome mool-update mool-updates \
         mool mool-new mool-doctor mool-clean mool-backup mool-ai mool-ailib \
         mool-stacks mool-devsetup mool-pkglib mool-ides mool-pkgs mool-monitor \
         mool-git-setup mool-snapshots; do
    install -Dm755 "$REPO/desktop/bin/$s" "$AIR/usr/local/bin/$s"
done

# Ambient local-AI shell layer (wtf / unknown-command helper). Sourced by login
# shells here and by interactive foot terminals via ~/.bashrc (in airootfs).
install -Dm644 "$REPO/desktop/etc/profile.d/mool-ai.sh" \
        "$AIR/etc/profile.d/mool-ai.sh"
install -Dm755 "$REPO/installer/mool-install" "$AIR/usr/local/bin/mool-install"
cat > "$AIR/usr/local/bin/intentd" <<'EOF'
#!/bin/bash
exec /usr/lib/mool/venv/bin/python /usr/lib/mool/intentd/intentd.py "$@"
EOF
chmod 755 "$AIR/usr/local/bin/intentd"

# archiso bakes squashfs perms from profiledef.sh's file_permissions, NOT from
# the staged mode -- any /usr/local/bin file missing there ends up 0644 and
# "Permission denied" on the booted ISO. This guard makes that drift a build
# failure instead of a runtime surprise (the bug that kept biting the mool* CLI).
for f in "$AIR"/usr/local/bin/*; do
    b="$(basename "$f")"
    grep -q "\"/usr/local/bin/$b\"\]=" "$WORK/profile/profiledef.sh" \
        || die "profiledef.sh has no file_permissions entry for /usr/local/bin/$b (would boot as 0644)"
done

install -Dm644 "$REPO/desktop/hyprland.conf" \
        "$AIR/home/mool/.config/hypr/hyprland.conf"
install -Dm644 "$REPO/desktop/waybar/config.jsonc" \
        "$AIR/home/mool/.config/waybar/config.jsonc"
install -Dm644 "$REPO/desktop/waybar/style.css" \
        "$AIR/home/mool/.config/waybar/style.css"
install -Dm644 "$REPO/desktop/wofi/style.css" \
        "$AIR/home/mool/.config/wofi/style.css"

# foot terminal: plain Ctrl+V paste + touchpad-friendly defaults.
install -Dm644 "$REPO/desktop/foot/foot.ini" \
        "$AIR/home/mool/.config/foot/foot.ini"

# swaync: notification center + Fedora-grade quick-settings control center.
install -Dm644 "$REPO/desktop/swaync/config.json" \
        "$AIR/home/mool/.config/swaync/config.json"
install -Dm644 "$REPO/desktop/swaync/style.css" \
        "$AIR/home/mool/.config/swaync/style.css"

# Lock screen (the "front page") and idle daemon. The wallpaper itself is
# painted by swaybg (exec-once in hyprland.conf), not a config file here.
for f in hyprlock.conf hypridle.conf; do
    install -Dm644 "$REPO/desktop/hypr/$f" "$AIR/home/mool/.config/hypr/$f"
done

# GNOME-grade GTK theming + standard XDG user dirs for the live user.
install -Dm644 "$REPO/desktop/gtk/settings.ini" \
        "$AIR/home/mool/.config/gtk-3.0/settings.ini"
install -Dm644 "$REPO/desktop/gtk/settings.ini" \
        "$AIR/home/mool/.config/gtk-4.0/settings.ini"
install -Dm644 "$REPO/desktop/gtk/user-dirs.dirs" \
        "$AIR/home/mool/.config/user-dirs.dirs"
# Default app associations (PDF -> evince, video -> mpv, web -> firefox).
install -Dm644 "$REPO/desktop/mimeapps.list" \
        "$AIR/home/mool/.config/mimeapps.list"
for d in Desktop Downloads Documents Music Pictures Videos; do
    install -d -m755 "$AIR/home/mool/$d"
done

# Rasterize every wallpaper SVG into the system backgrounds dir. The neon
# "aurora" is the default (referenced by hyprland.conf's swaybg exec-once and
# hyprlock.conf); the rest populate the mool-wallpaper picker.
install -d "$AIR/usr/share/backgrounds/mool"
for svg in "$REPO"/desktop/wallpaper/*.svg; do
    rsvg-convert -w 3840 -h 2160 "$svg" \
        -o "$AIR/usr/share/backgrounds/mool/$(basename "${svg%.svg}").png"
done
# Back-compat: keep mool.png pointing at the default for anything still
# referencing the old name.
cp "$AIR/usr/share/backgrounds/mool/aurora.png" \
   "$AIR/usr/share/backgrounds/mool/mool.png"

for u in mool-intentd.socket mool-intentd.service mool-tasks.slice; do
    install -Dm644 "$REPO/units/$u" "$AIR/etc/systemd/user/$u"
done

# A Windows checkout may carry CRLF; the kernel's shebang parser does not.
find "$AIR/usr/local/bin" "$AIR/usr/lib/mool" "$AIR/home" "$AIR/etc" \
     -type f -exec sed -i 's/\r$//' {} +

# Pre-answer systemd-firstboot: with locale/hostname already in airootfs,
# the timezone is the one missing piece -- without it the live boot stops
# at an interactive "Initial Setup" console prompt before the desktop.
ln -sf /usr/share/zoneinfo/UTC "$AIR/etc/localtime"

say "[3/6] unit enablement (presets document intent; wants-links make the live boot real)"
mkdir -p "$AIR/etc/systemd/system/multi-user.target.wants" \
         "$AIR/etc/systemd/system/sockets.target.wants" \
         "$AIR/etc/systemd/user/sockets.target.wants"
ln -sf ../moold.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/moold.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/NetworkManager.service"
ln -sf /usr/lib/systemd/system/bluetooth.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/bluetooth.service"
ln -sf /usr/lib/systemd/system/power-profiles-daemon.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/power-profiles-daemon.service"
ln -sf ../mool-live-unlock.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/mool-live-unlock.service"
ln -sf ../mool-persist.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/mool-persist.service"
ln -sf ../mool-firstboot-tz.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/mool-firstboot-tz.service"
ln -sf /usr/lib/systemd/system/systemd-timesyncd.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/systemd-timesyncd.service"
# Printing: avahi advertises/discovers DNS-SD printers; CUPS is socket-
# activated so the daemon only starts on first print/admin access.
ln -sf /usr/lib/systemd/system/avahi-daemon.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/avahi-daemon.service"
ln -sf /usr/lib/systemd/system/cups.socket \
   "$AIR/etc/systemd/system/sockets.target.wants/cups.socket"
# Docker, socket-activated so the daemon only spins up on first use (near-zero
# idle cost on the live image). Group membership for rootless use is granted on
# the installed system by mool-install; live users run it via sudo.
ln -sf /usr/lib/systemd/system/docker.socket \
   "$AIR/etc/systemd/system/sockets.target.wants/docker.socket"
ln -sf ../mool-intentd.socket \
   "$AIR/etc/systemd/user/sockets.target.wants/mool-intentd.socket"

# Faster boot: NetworkManager-wait-online stalls multi-user until the link is
# up (often many seconds, pointless for a desktop). Mask it -- mool-firstboot-tz
# retries on its own and timesyncd syncs whenever a network appears.
ln -sf /dev/null "$AIR/etc/systemd/system/NetworkManager-wait-online.service"

say "[4/6] python venv ($([ "$LITE" = 1 ] && echo lite || echo full))"
rm -rf "$VENV"
mkdir -p "$(dirname "$VENV")"
python -m venv "$VENV"
"$VENV/bin/pip" install --quiet --upgrade pip wheel
"$VENV/bin/pip" install --quiet sqlite-vec dbus-fast
if [[ $LITE != 1 ]]; then
    "$VENV/bin/pip" install --quiet sentence-transformers
    # Pre-bake the model: the live ISO must never need the network.
    HF_HOME="$AIR/var/lib/mool/hf-cache" "$VENV/bin/python" - <<'EOF'
from sentence_transformers import SentenceTransformer
SentenceTransformer("all-MiniLM-L6-v2").encode(["warm the cache"])
print("model cached for offline use")
EOF
fi
mkdir -p "$AIR/usr/lib/mool"
cp -a "$VENV" "$AIR/usr/lib/mool/venv"

say "[5/6] mkarchiso"
mkarchiso -v -w "$WORK/work" -o "$WORK/out" "$WORK/profile"

say "[6/6] artifacts"
mkdir -p "$REPO/out"
cp "$WORK/out/"*.iso "$REPO/out/"
(cd "$REPO/out" && sha256sum ./*.iso | tee SHA256SUMS)
say "done: $(ls "$REPO"/out/*.iso)"
