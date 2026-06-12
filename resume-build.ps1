# Run AFTER the reboot that activates Virtual Machine Platform.
# Registers the Arch WSL distro and builds the Mool ISO (lite profile).
#   .\resume-build.ps1
$ErrorActionPreference = "Stop"
$env:WSL_UTF8 = "1"

# 1. register the distro (idempotent if already present)
$have = (wsl.exe --list --quiet) -join " "
if ($have -notmatch "archlinux") {
    wsl.exe --install archlinux --no-launch
}
wsl.exe -d archlinux -u root -- cat /etc/arch-release
if (-not $?) { throw "archlinux distro failed to start - is virtualization active?" }

# 2. fresh-image housekeeping (idempotent)
wsl.exe -d archlinux -u root -- bash -c "pacman-key --init && pacman-key --populate archlinux"

# 3. build (lite: no torch). Stages to disk-backed /root (the default /tmp
#    is a ~4G tmpfs - too small for the airootfs); ISO lands in .\out\
New-Item -ItemType Directory -Force "$PSScriptRoot\out" | Out-Null
wsl.exe -d archlinux -u root -- bash -c "set -o pipefail; sed 's/\r$//' /mnt/c/Projects/Personal/Mool/build.sh > /tmp/build.sh && MOOL_WORK=/root/mool-build MOOL_LITE=1 bash /tmp/build.sh /mnt/c/Projects/Personal/Mool 2>&1 | tee /mnt/c/Projects/Personal/Mool/out/build.log"
if ($LASTEXITCODE -ne 0) { throw "build failed - see out\build.log" }

# 4. confirm + checksum
Get-ChildItem "$PSScriptRoot\out\*.iso" | ForEach-Object {
    "{0}  {1:N0} MB" -f $_.Name, ($_.Length / 1MB)
    (Get-FileHash $_ -Algorithm SHA256).Hash + "  " + $_.Name
}
