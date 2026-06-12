# Mool live session: straight into the compositor on the first VT.
if [ -z "$WAYLAND_DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
    # VMs without GPU passthrough still get a desktop
    export WLR_RENDERER_ALLOW_SOFTWARE=1
    exec Hyprland
fi
