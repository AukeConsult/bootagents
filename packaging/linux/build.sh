#!/bin/sh
# Builds the standalone Linux packages in Docker, from a Linux or macOS shell (see build.ps1 for Windows):
#     packaging/linux/build.sh [linux/amd64|linux/arm64]     -> dist-linux/bootagents-linux-<cpu>.tar.gz
# The build also unpacks the result in a clean image and runs it (smoke.sh); if that fails, so does this.
# Without Docker, on a Linux machine with Python 3.10+:  pip install ".[build]" && pyinstaller bootagents.spec --noconfirm
set -eu
root=$(cd "$(dirname "$0")/../.." && pwd)
platform="${1:-linux/amd64}"
docker build --platform "$platform" --build-arg "PYTHON=${PYTHON:-3.13}" --target out --output "type=local,dest=$root/dist-linux" \
    -f "$root/packaging/linux/Dockerfile" "$root"
ls -lh "$root/dist-linux"
