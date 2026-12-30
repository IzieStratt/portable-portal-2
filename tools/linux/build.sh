#!/usr/bin/env bash
# Build a Linux target inside a Docker container (for example Colima on a Mac).
# Usage: tools/linux/build.sh <build_macos.py args...>   e.g. tools/linux/build.sh all portal2_osx -j 2
# Output goes to build_linux/, or build_linux_<arch>/ with --arch. build_macos/ is not touched.
# With --self-contained ASSETS, the container gets to read that archive or folder too.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
IMAGE=portal2-linux-build
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker build -t "$IMAGE" "$REPO/tools/linux"

assets_mount=()
container_args=()
while [ "$#" -gt 0 ]; do
  if [ "$1" = --self-contained ]; then
    [ -e "${2:-}" ] || { echo "build.sh: --self-contained needs the archive from tools/assets.py or its folder" >&2; exit 2; }
    assets_mount=(-v "$(cd "$(dirname "$2")" && pwd)/$(basename "$2"):/assets:ro")
    container_args+=(--self-contained /assets)
    shift 2
  else
    container_args+=("$1")
    shift
  fi
done

# Bash 3.2 + set -u: "${arr[@]}" on an empty array is unbound; the
# ${arr[@]+...} form expands to nothing instead.
exec docker run --rm --memory=3g --cpus=4 -v "$REPO:/repo" "${assets_mount[@]+"${assets_mount[@]}"}" -w /repo "$IMAGE" \
  python3 build_macos.py --platform linux "${container_args[@]+"${container_args[@]}"}"
