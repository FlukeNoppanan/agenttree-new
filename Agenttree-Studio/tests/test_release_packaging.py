"""The release bundle must be reproducible and include only intended inputs."""

from hashlib import sha256
from tarfile import open as open_tar

import pytest

from scripts import package_studio_release as release


def test_release_archive_excludes_local_state_and_reproduces_checksum(tmp_path, monkeypatch):
    names = release.ROOT_FILES | {f"frontend/{path}" for path in release.FRONTEND_FILES} | {
        f"backend/{path}" for path in release.BACKEND_FILES
    }
    names |= {
        "backend/main.py", "alembic/versions/example.py", "frontend/src/router.tsx",
        "frontend/public/christmas/tree.webp", "frontend/src/private.webp",
        ".env", ".aws/credentials", "data/encryption.key", "data/snapshot.tar.gz",
        "backend/private.pem", "workspace/local.sqlite", "workspace/credentials.json",
        "frontend/src/router.test.tsx", "frontend/src/.env.json", "frontend/src/credentials.json", "frontend/.env",
    }
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture only")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    deleted = "frontend/src/pages/trees/removed-route.tsx"
    monkeypatch.setattr(release, "git", lambda *args: deleted.encode() if "-d" in args else
                        b"\0".join(name.encode() for name in names | {deleted}))
    wheel = "agenttree-0.2.3rc1-py3-none-any.whl"
    (tmp_path / "requirements-docker.txt").write_text(f"agenttree @ file:///app/.release/core/{wheel}")
    content = b"test wheel bytes"
    (tmp_path / wheel).write_bytes(content)
    checksum = tmp_path / "SHA256SUMS"
    checksum.write_text(f"{sha256(content).hexdigest()}  {wheel}\n")

    contents = release.read_release_files(tmp_path)
    for name in ("backend/main.py", "frontend/src/router.tsx", "frontend/public/christmas/tree.webp",
                 "docs/public-api-v3.md", "docs/public-api-v3.openapi.json", "workspace/.gitkeep",
                 f".release/core/{wheel}"):
        assert name in contents
    assert deleted not in contents
    for name in (".env", ".aws/credentials", "data/encryption.key", "data/snapshot.tar.gz",
                 "backend/private.pem", "workspace/local.sqlite", "workspace/credentials.json", "frontend/src/private.webp",
                 "frontend/src/router.test.tsx", "frontend/src/.env.json", "frontend/src/credentials.json", "frontend/.env"):
        assert name not in contents

    first, second = (tmp_path / f"{variant}.tar.gz" for variant in ("a", "b"))
    release.package(first, contents, 1_700_000_000)
    release.package(second, contents, 1_700_000_000)
    assert first.read_bytes() == second.read_bytes()
    with open_tar(first) as archive:
        assert set(archive.getnames()) == {f"Agenttree-Studio/{name}" for name in contents}
        assert archive.extractfile(f"Agenttree-Studio/.release/core/{wheel}").read() == content

    checksum.write_text(f"{'0' * 64}  {wheel}\n")
    with pytest.raises(ValueError, match="did not pass"):
        release.read_release_files(tmp_path)
