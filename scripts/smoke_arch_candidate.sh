#!/usr/bin/env bash
# User-local installation of the verified payload. CI also exercises pacman -U.
set -euo pipefail
out=$(realpath "$1")
python=$2
(
    cd "$out/package"
    sha256sum --check SHA256SUMS
)
shopt -s nullglob
packages=("$out/package/"*.pkg.tar.zst)
[[ ${#packages[@]} == 1 ]]
mkdir "$out/install"
bsdtar -xf "${packages[0]}" -C "$out/install"
test -x "$out/install/usr/bin/localmind"
sh -n "$out/install/usr/bin/localmind"
desktop-file-validate "$out/install/usr/share/applications/localmind.desktop"
"$python" scripts/quality_smoke.py installed "$out/installed" --source "$out/install/usr/lib/localmind"
"$python" scripts/quality_smoke.py desktop "$out/installed" --source "$out/install/usr/lib/localmind"
