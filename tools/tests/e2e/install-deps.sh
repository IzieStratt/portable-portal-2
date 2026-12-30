#!/usr/bin/env bash
# Install what the end-to-end tests need on Debian 13, besides tools/linux/install-deps.sh.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
# what Wine loads by name to draw, play sound and read input in 32-bit Windows games
wine=()
[ "$(dpkg --print-architecture)" != amd64 ] || wine=({libgl1,libgl1-mesa-dri,libglx-mesa0,libasound2-plugins}:i386
  {libxcomposite1,libxcursor1,libxi6,libxinerama1,libxrandr2,libsdl2-2.0-0}:i386)
apt-get install -y --no-install-recommends xvfb openbox xdotool ffmpeg fonts-dejavu-core strace unzip zstd \
  qemu-user libgl1-mesa-dri:{amd64,arm64,armhf} libglx-mesa0:{amd64,arm64,armhf} "${wine[@]}"
