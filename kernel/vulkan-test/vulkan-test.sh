#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
   printf '%s\n' \
      "Usage: $0 [shader.spv]" \
      "" \
      "Compiles vulkan_test.c, prints vulkaninfo summary, runs the compute proof." \
      "Default shader: ./panvk_test.spv" \
      "Install driver first: ./driver/install-driver.sh"
   exit 0
fi

dir=$(cd -- "$(dirname -- "$0")" && pwd)
spv=${1:-"$dir/panvk_test.spv"}

[[ -r "$spv" ]] || { printf 'shader fehlt: %s\n' "$spv" >&2; exit 1; }
command -v gcc >/dev/null || { printf 'gcc fehlt: apt install gcc\n' >&2; exit 1; }
command -v vulkaninfo >/dev/null || { printf 'vulkaninfo fehlt: apt install vulkan-tools\n' >&2; exit 1; }

cp "$spv" /tmp/panvk_test.spv
gcc -O2 -Wall -o /tmp/panvk_vulkan_test "$dir/vulkan_test.c" -lvulkan
vulkaninfo --summary | grep -E 'deviceName|driverID|driverName|driverInfo|conformanceVersion'
/tmp/panvk_vulkan_test
