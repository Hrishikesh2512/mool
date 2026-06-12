# Mool OS ISO build from a Windows host via Docker Desktop.
#   .\build.ps1            full image (sentence-transformers baked in)
#   .\build.ps1 -Lite      ~2.3GB smaller; hashing-fallback embeddings
# The repo mounts at /mool; build.sh stages everything to container-local
# /tmp (squashfs cannot be built on the NTFS/9p mount) and copies the
# finished ISO back to .\out\.
param([switch]$Lite)

$lite = if ($Lite) { "1" } else { "0" }
docker run --privileged --rm -e MOOL_LITE=$lite -v "${PWD}:/mool" archlinux:latest `
    bash -c "sed 's/\r$//' /mool/build.sh > /tmp/build.sh && bash /tmp/build.sh /mool"
