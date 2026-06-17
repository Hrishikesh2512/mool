#!/usr/bin/env bash
# Mool OS archiso profile
# shellcheck disable=SC2034

iso_name="mool"
iso_label="MOOL_$(date --date="@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y%m)"
iso_publisher="Mool OS Project"
iso_application="Mool OS Live — Semantic Intent OS"
iso_version="$(date --date="@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y.%m.%d)"
install_dir="arch"
buildmodes=('iso')
# UEFI-only (GRUB). Modern VMs (Hyper-V gen2, QEMU+OVMF, VirtualBox EFI)
# and hardware all boot this; add bios.syslinux.* modes if legacy BIOS
# support is ever needed.
bootmodes=('uefi-x64.grub.esp' 'uefi-x64.grub.eltorito')
arch="x86_64"
pacman_conf="pacman.conf"
airootfs_image_type="squashfs"
airootfs_image_tool_options=('-comp' 'zstd' '-Xcompression-level' '19' '-b' '1M')

file_permissions=(
  ["/etc/sudoers.d/g_wheel"]="0:0:0440"
  ["/home/mool"]="1000:1000:0750"
  ["/home/mool/.bash_profile"]="1000:1000:0644"
  ["/home/mool/.config"]="1000:1000:0755"
  ["/home/mool/.config/hypr"]="1000:1000:0755"
  ["/home/mool/.config/hypr/hyprland.conf"]="1000:1000:0644"
  ["/home/mool/.config/waybar"]="1000:1000:0755"
  ["/home/mool/.config/waybar/config.jsonc"]="1000:1000:0644"
  ["/home/mool/.config/waybar/style.css"]="1000:1000:0644"
  ["/home/mool/.config/hypr/hyprlock.conf"]="1000:1000:0644"
  ["/home/mool/.config/hypr/hypridle.conf"]="1000:1000:0644"
  ["/home/mool/.config/user-dirs.dirs"]="1000:1000:0644"
  ["/home/mool/.config/mimeapps.list"]="1000:1000:0644"
  ["/home/mool/.config/gtk-3.0"]="1000:1000:0755"
  ["/home/mool/.config/gtk-3.0/settings.ini"]="1000:1000:0644"
  ["/home/mool/.config/gtk-4.0"]="1000:1000:0755"
  ["/home/mool/.config/gtk-4.0/settings.ini"]="1000:1000:0644"
  ["/home/mool/Desktop"]="1000:1000:0755"
  ["/home/mool/Downloads"]="1000:1000:0755"
  ["/home/mool/Documents"]="1000:1000:0755"
  ["/home/mool/Music"]="1000:1000:0755"
  ["/home/mool/Pictures"]="1000:1000:0755"
  ["/home/mool/Videos"]="1000:1000:0755"
  ["/usr/local/bin/intentd"]="0:0:0755"
  ["/usr/local/bin/mool-hud"]="0:0:0755"
  ["/usr/local/bin/mool-router"]="0:0:0755"
  ["/usr/local/bin/mool-status"]="0:0:0755"
  ["/usr/local/bin/mool-launch"]="0:0:0755"
  ["/usr/local/bin/mool-keys"]="0:0:0755"
  ["/usr/local/bin/mool-power"]="0:0:0755"
  ["/usr/local/bin/mool-osd"]="0:0:0755"
  ["/usr/local/bin/mool-settings"]="0:0:0755"
  ["/usr/local/bin/mool-wallpaper"]="0:0:0755"
  ["/usr/local/bin/mool-persist"]="0:0:0755"
  ["/usr/local/bin/mool-firstboot-tz"]="0:0:0755"
  ["/usr/local/bin/mool-minimize"]="0:0:0755"
  ["/usr/local/bin/mool-minimized"]="0:0:0755"
  ["/usr/local/bin/mool-welcome"]="0:0:0755"
  ["/usr/local/bin/mool-update"]="0:0:0755"
  ["/usr/local/bin/mool-updates"]="0:0:0755"
  ["/usr/local/bin/mool-install"]="0:0:0755"
  ["/etc/NetworkManager/dispatcher.d/50-mool-timesync"]="0:0:0755"
  ["/etc/systemd/timesyncd.conf.d/mool.conf"]="0:0:0644"
  ["/home/mool/.config/swaync"]="1000:1000:0755"
  ["/home/mool/.config/swaync/config.json"]="1000:1000:0644"
  ["/home/mool/.config/swaync/style.css"]="1000:1000:0644"
)
