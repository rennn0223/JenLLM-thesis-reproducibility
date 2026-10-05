#!/usr/bin/env bash
# Install no system packages; extract one pinned official Jazzy arm64 package.
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
version='2.0.10-5noble.20260903.003537'
archive="ros-jazzy-laser-filters_${version}_arm64.deb"
digest='f07129f8371d46ed934dd1c827aee28b8007968fc096328b934ac21eae5a22bd'
[[ "$(dpkg --print-architecture)" == arm64 ]] || { echo 'This pinned overlay is arm64 only.' >&2; exit 2; }
destination="$project_root/build/laser-filters-overlay"
[[ ! -e "$destination" ]] || { echo 'Overlay exists; refusing to overwrite it.' >&2; exit 2; }
staging="$(mktemp -d)"
trap 'rm -rf -- "$staging"' EXIT
cd "$staging"
apt-get download "ros-jazzy-laser-filters=$version"
echo "$digest  $archive" | sha256sum --check --status
mkdir -p "$project_root/build"
dpkg-deb -x "$archive" "$staging/extracted"
cp "$archive" "$staging/extracted/"
mv "$staging/extracted" "$destination"
echo "Prepared pinned laser_filters overlay: $destination"
