#!/usr/bin/env bash
set -euo pipefail

host=${1:-farrizdesignpro@192.168.1.7}
dir=$(cd -- "$(dirname -- "$0")" && pwd)/driver

scp -r -q "$dir" "$host:/tmp/"
ssh -t "$host" '/tmp/driver/install-driver.sh'
