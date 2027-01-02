#!/usr/bin/env bash
set -x
exec > /tmp/panvk-proof.log 2>&1

dir=$(cd -- "$(dirname -- "$0")" && pwd)

"$dir/driver/install-driver.sh"

date -Is
uname -a
python3 -m json.tool /usr/share/vulkan/icd.d/panfrost_icd.aarch64.json
file /usr/lib/libvulkan_panfrost.so
sha256sum /usr/lib/libvulkan_panfrost.so

VK_LOADER_DEBUG=all vulkaninfo --summary
echo "vulkaninfo_exit=$?"

WAYLAND_DISPLAY=wayland-1 XDG_RUNTIME_DIR=/run/user/1001 XDG_SESSION_TYPE=wayland timeout 40 vkcube --wsi wayland --c 60 --suppress_popups
echo "vkcube_exit=$?"

"$dir/vulkan-test.sh"
echo "compute_exit=$?"

set +x
