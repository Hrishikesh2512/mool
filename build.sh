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
pacman -Syu --noconfirm --needed archiso grub python git

say "[2/6] staging profile (repo is the single source of truth)"
rm -rf "$WORK"
mkdir -p "$WORK"
cp -r "$REPO/iso" "$WORK/profile"
AIR="$WORK/profile/airootfs"

install -Dm644 "$REPO/intentd/intentd.py" "$AIR/usr/lib/mool/intentd/intentd.py"
mkdir -p "$AIR/usr/lib/mool/moold"
cp "$REPO"/moold/mool_enricher.py "$REPO"/moold/mool_sensor.bpf.c \
   "$REPO"/moold/mool_events.h "$REPO"/moold/Makefile \
   "$AIR/usr/lib/mool/moold/"
cp -r "$REPO/moold/testdata" "$AIR/usr/lib/mool/moold/"

for s in mool-hud mool-router mool-status; do
    install -Dm755 "$REPO/desktop/bin/$s" "$AIR/usr/local/bin/$s"
done
cat > "$AIR/usr/local/bin/intentd" <<'EOF'
#!/bin/bash
exec /usr/lib/mool/venv/bin/python /usr/lib/mool/intentd/intentd.py "$@"
EOF
chmod 755 "$AIR/usr/local/bin/intentd"

install -Dm644 "$REPO/desktop/hyprland.conf" \
        "$AIR/home/mool/.config/hypr/hyprland.conf"
install -Dm644 "$REPO/desktop/waybar/config.jsonc" \
        "$AIR/home/mool/.config/waybar/config.jsonc"
install -Dm644 "$REPO/desktop/waybar/style.css" \
        "$AIR/home/mool/.config/waybar/style.css"
install -Dm644 "$REPO/desktop/wofi/style.css" \
        "$AIR/home/mool/.config/wofi/style.css"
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
         "$AIR/etc/systemd/user/sockets.target.wants"
ln -sf ../moold.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/moold.service"
ln -sf /usr/lib/systemd/system/NetworkManager.service \
   "$AIR/etc/systemd/system/multi-user.target.wants/NetworkManager.service"
ln -sf ../mool-intentd.socket \
   "$AIR/etc/systemd/user/sockets.target.wants/mool-intentd.socket"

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
