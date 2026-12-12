#!/usr/bin/env bash
# Build the archived, checked commit twice using canonical anonymous paths.
set -euo pipefail
out=$(realpath "$1")
sha=$2
python=$3

if [[ $(git rev-parse HEAD) != "$sha" || -n $(git status --porcelain) ]]; then
    echo "Expected a clean checkout of $sha" >&2
    exit 1
fi

source_dir=/tmp/localmind-source
build_dir=/tmp/localmind-build
mkdir "$source_dir"
trap 'rmdir "$source_dir"' EXIT
mkdir "$build_dir"
trap 'rm -rf -- "$source_dir" "$build_dir"' EXIT
git archive "$sha" | tar -x -C "$source_dir"
epoch=$(git show -s --format=%ct "$sha")
mkdir -p "$out/package" "$out/reproducibility"
for pass in package reproducibility; do
    (
        cd "$source_dir"
        env SOURCE_DATE_EPOCH="$epoch" BUILDDIR="$build_dir" LOCALMIND_SOURCE_REVISION="$sha" \
            PACKAGER='LocalMind <96255527+wiseakk@users.noreply.github.com>' \
            PKGDEST="$out/$pass" makepkg --noconfirm --nodeps --cleanbuild
    )
done
shopt -s nullglob
packages=("$out/package/"*.pkg.tar.zst)
[[ ${#packages[@]} == 1 ]]
package=${packages[0]}
cmp "$package" "$out/reproducibility/${package##*/}"
"$python" scripts/verify_arch_package.py "$package" --source "$source_dir" --revision "$sha"
(
    cd "$out/package"
    sha256sum -- "${package##*/}" > SHA256SUMS
)
"$python" - "$out" "$sha" "$package" <<'PY'
import json
from pathlib import Path
import sys

out, sha, package = sys.argv[1:]
out, package = Path(out), Path(package)
checksum = (out / "package" / "SHA256SUMS").read_text().split()[0]
(out / "build.json").write_text(json.dumps({
    "source_sha": sha, "package": package.relative_to(out).as_posix(), "sha256": checksum,
    "format": "Arch package", "reproducible_in_two_builds": True,
}, indent=2) + "\n")
PY
