"""Package the Studio release inputs and checksummed Core wheel without local state."""

import argparse
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = {
    ".dockerignore", ".env.example", ".env.railway.example", "README.md", "alembic.ini",
    "compose.yaml", "requirements-base.txt", "requirements-build.lock", "requirements-docker.txt",
    "requirements-release-constraints.txt", "requirements.txt", "scripts/build_core_release.sh",
    "scripts/package_studio_release.py", "workspace/.gitkeep",
    "docs/getting-started.md", "docs/core-runtime-integration.md",
    "docs/public-api-v1.md", "docs/public-api-v2.md", "docs/public-api-v3.md",
    "docs/public-api-v3.openapi.json",
}
FRONTEND_FILES = {
    "Dockerfile", "Dockerfile.railway", "index.html", "nginx.railway.conf.template",
    "package.json", "package-lock.json", "start-railway.sh", "tsconfig.json",
    "tsconfig.app.json", "tsconfig.node.json", "vite.config.ts",
}
BACKEND_FILES = {
    "Dockerfile", "Dockerfile.railway", "docker-entrypoint.sh", "downloads/agenttree-cli-0.1.0.zip",
}
SOURCE_SUFFIXES = {".css", ".json", ".svg", ".ts", ".tsx"}


def allowed(name: str) -> bool:
    if name in ROOT_FILES:
        return True
    path = PurePosixPath(name)
    if path.is_absolute() or any(
        part.startswith(".") or part.casefold() in {
            "__pycache__", "node_modules", "credentials", "credentials.json", "secrets.json",
        } for part in path.parts
    ):
        return False
    directory, _, relative = name.partition("/")
    if directory == "alembic":
        return path.suffix in {".py", ".mako"}
    if directory == "backend":
        return relative in BACKEND_FILES or path.suffix == ".py"
    if directory == "frontend":
        if relative.startswith("public/") and path.suffix == ".webp":
            return True
        return relative in FRONTEND_FILES or (
            relative.startswith(("src/", "public/")) and path.suffix in SOURCE_SUFFIXES
            and ".test." not in path.name and ".spec." not in path.name
        )
    return False


def git(*arguments: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(ROOT), *arguments])


def read_release_files(wheel_dir: Path) -> dict[str, bytes]:
    names = set(git("ls-files", "-c", "-o", "--exclude-standard", "-z").split(b"\0"))
    deleted = set(git("ls-files", "-d", "-z").split(b"\0"))
    contents = {}
    for entry in sorted(names - deleted - {b""}):
        name = entry.decode()
        if allowed(name):
            path = ROOT / name
            if not path.is_file() or path.resolve() != path:
                raise ValueError(f"Release input must be a regular source file: {name}")
            contents[name] = path.read_bytes()
    required = ROOT_FILES | {f"frontend/{name}" for name in FRONTEND_FILES} | {f"backend/{name}" for name in BACKEND_FILES}
    if missing := required - contents.keys():
        raise ValueError(f"Missing required release inputs: {', '.join(sorted(missing))}")
    wheel_name = re.search(rb"file:///app/\.release/core/(\S+\.whl)", contents["requirements-docker.txt"])
    if wheel_name is None:
        raise ValueError("Docker requirements must reference the packaged Core wheel")
    name = wheel_name[1].decode()
    if not re.fullmatch(r"agenttree-[a-zA-Z0-9._-]+\.whl", name):
        raise ValueError("Unexpected Core wheel filename")
    wheel = (wheel_dir / name).read_bytes()
    manifest = (wheel_dir / "SHA256SUMS").read_text()
    if manifest.strip() != f"{sha256(wheel).hexdigest()}  {name}":
        raise ValueError("Core wheel did not pass the release checksum")
    contents.update({f".release/core/{name}": wheel, ".release/core/SHA256SUMS": manifest.encode()})
    return contents


def package(output: Path, contents: dict[str, bytes], epoch: int) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as destination, gzip.GzipFile(fileobj=destination, filename="", mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            for name, data in sorted(contents.items()):
                member = tarfile.TarInfo(f"Agenttree-Studio/{name}")
                member.mode = 0o755 if name.endswith(".sh") else 0o644
                member.mtime = epoch
                member.size = len(data)
                archive.addfile(member, BytesIO(data))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--wheel-dir", type=Path, default=ROOT / ".release/core")
    arguments = parser.parse_args()
    contents = read_release_files(arguments.wheel_dir)
    epoch = int(git("show", "-s", "--format=%ct", "HEAD"))
    package(arguments.output, contents, epoch)
    print(f"Packaged {len(contents)} files into {arguments.output}")


if __name__ == "__main__":
    main()
