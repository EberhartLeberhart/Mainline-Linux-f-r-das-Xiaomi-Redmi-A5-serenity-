#!/usr/bin/env bash
set -euo pipefail

dir=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$dir"

sha256sum -c SHA256SUMS
sudo install -d /usr/share/vulkan/icd.d
sudo install -m 755 libvulkan_panfrost.so /usr/lib/libvulkan_panfrost.so
sudo install -m 755 libSPIRV-Tools.so /usr/lib/libSPIRV-Tools.so
sudo install -m 644 panfrost_icd.aarch64.json /usr/share/vulkan/icd.d/panfrost_icd.aarch64.json
sudo ldconfig
sha256sum /usr/lib/libvulkan_panfrost.so
