#!/usr/bin/env bash
# Install what the Linux targets need on Debian 13, and the Windows targets too on an x86_64 host.
# Changes system packages, so run it as root in a container or a disposable machine.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
host="$(dpkg --print-architecture)"
arches=(amd64 arm64 armhf)
# every debian package comes from this moment of https://snapshot.debian.org
snapshot=20261228T000000Z

# builds of one -dev package for different architectures can disagree about a man page
printf 'path-exclude=/usr/share/man/*\npath-exclude=/usr/share/doc/*\n' > /etc/dpkg/dpkg.cfg.d/no-docs

# http, because a bare image has no certificates. apt checks debian's signature instead
from_snapshot() { printf 'Types: deb\nURIs: http://snapshot.debian.org/archive/%s/%s\nSuites: %s\nComponents: main\nCheck-Valid-Until: no\nSigned-By: /usr/share/keyrings/debian-archive-keyring.pgp\n\n' "$1" "$snapshot" "$2"; }
{ from_snapshot debian 'trixie trixie-updates'; from_snapshot debian-security trixie-security; } > /etc/apt/sources.list.d/debian.sources
# over 1000 also replaces newer versions that the machine already has
printf 'Package: *\nPin: release o=Debian\nPin-Priority: 1001\n' > /etc/apt/preferences.d/snapshot
printf 'Acquire::Retries "5";\n' > /etc/apt/apt.conf.d/snapshot

packages=(clang lld llvm git ca-certificates python3 perl patchelf binutils zstd)
# tools/libraries.py and tools/shaders/build.py
packages+=(gcc-mingw-w64-i686 gcc-mingw-w64-x86-64 make libstring-crc32-perl curl 7zip pkgconf)
for triplet in x86-64-linux-gnu aarch64-linux-gnu arm-linux-gnueabihf; do
  packages+=("gcc-$triplet" "g++-$triplet")
done
# the second and third lines are for tools/libraries.py to compile SDL
for arch in "${arches[@]}"; do
  dpkg --add-architecture "$arch"
  for lib in libc6 libfreetype libfontconfig zlib1g libbz2 libgl uuid \
    libx11 libxext libxcursor libxi libxfixes libxrandr libxss libegl libwayland libxkbcommon libdecor-0 \
    libpulse libpipewire-0.3 libasound2 libudev libdbus-1; do
    packages+=("$lib-dev:$arch")
  done
done
if [ "$host" = amd64 ]; then
  dpkg --add-architecture i386
  packages+=(wine wine64 wine32:i386 ninja-build rsync patch msitools)
fi

apt-get update
apt-get dist-upgrade -y --allow-downgrades
apt-get install -y --no-install-recommends "${packages[@]}"
