#!/bin/sh
# Build one wheel from the selected Core checkout without changing its working tree.
set -eu
studio_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
if [ -n "${1:-}" ]; then
    core_dir=$(CDPATH='' cd -- "$1" && pwd)
elif [ -d "$studio_dir/../Agenttree Core" ]; then
    core_dir=$(CDPATH='' cd -- "$studio_dir/../Agenttree Core" && pwd)
elif [ -d "$studio_dir/../AgentTree-Core" ]; then
    core_dir=$(CDPATH='' cd -- "$studio_dir/../AgentTree-Core" && pwd)
else
    core_dir=$(CDPATH='' cd -- "$studio_dir/../Agenttree" && pwd)
fi
build_python=${AGENTTREE_BUILD_PYTHON:-python3}
output="$studio_dir/.release/core"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT HUP INT TERM

export SOURCE_DATE_EPOCH
SOURCE_DATE_EPOCH=$(git -C "$core_dir" show -s --format=%ct HEAD)
"$build_python" - "$studio_dir/requirements-build.lock" <<'PY'
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from sys import argv

lock = Path(argv[1])
for requirement in lock.read_text().splitlines():
    if not requirement or requirement.startswith("#"):
        continue
    package, expected = requirement.split("==")
    try:
        installed = version(package)
    except PackageNotFoundError:
        installed = None
    if installed != expected:
        raise SystemExit(f"Wheel build requires {requirement}; install the pinned toolchain from {lock}")
PY
mkdir -p "$scratch/source" "$scratch/dist" "$output"
tar -C "$core_dir" --exclude='__pycache__' --exclude='*.pyc' \
    -cf "$scratch/core-source.tar" pyproject.toml README.md MANIFEST.in src
tar -C "$scratch/source" -xf "$scratch/core-source.tar"
"$build_python" -m build --wheel --no-isolation --outdir "$scratch/dist" "$scratch/source"
wheel=$(sed -n 's|.*file:///app/\.release/core/||p' "$studio_dir/requirements-docker.txt")
test -f "$scratch/dist/$wheel"
cp "$scratch/dist/$wheel" "$output/$wheel"
(cd "$output" && sha256sum "$wheel" > SHA256SUMS && sha256sum -c SHA256SUMS)
