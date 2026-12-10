#!/usr/bin/env bash
# GitHub runner images do not always contain the Ubuntu package sources.
set -euo pipefail

. /etc/os-release
case "${ID:-}:${VERSION_CODENAME:-}:$(dpkg --print-architecture)" in
  ubuntu:noble:amd64|ubuntu:resolute:amd64) ;;
  *) echo "Unsupported image for the hosted Pi Qt runtime setup" >&2; exit 1 ;;
esac
keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg
test -r "$keyring"

work_dir="$(mktemp -d)"
trap 'rm -rf -- "$work_dir"' EXIT
# APT drops download privileges to _apt; the source must be readable.
chmod 0755 "$work_dir"
cat > "$work_dir/ubuntu.sources" <<EOF
Types: deb
URIs: https://archive.ubuntu.com/ubuntu/
Suites: ${VERSION_CODENAME} ${VERSION_CODENAME}-updates
Components: main restricted universe multiverse
Signed-By: $keyring

Types: deb
URIs: https://security.ubuntu.com/ubuntu/
Suites: ${VERSION_CODENAME}-security
Components: main restricted universe multiverse
Signed-By: $keyring
EOF
chmod 0644 "$work_dir/ubuntu.sources"

# Limit both commands to these signed archives without modifying the image's
# system sources. Keep unrelated cached index files untouched.
apt_options=(
  -o "Dir::Etc::sourcelist=$work_dir/ubuntu.sources"
  -o "Dir::Etc::sourceparts=-"
  -o "APT::Get::List-Cleanup=false"
  -o "Acquire::Retries=3"
)
sudo apt-get "${apt_options[@]}" -o APT::Update::Error-Mode=any update
sudo apt-get "${apt_options[@]}" install -y \
  libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 \
  libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
  libxcb-shape0 libxcb-xinerama0 libxcb-xinput0
