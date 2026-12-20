"""Install pinned official MCP packages; callers cannot supply executable commands."""
from pathlib import Path
import shutil
import subprocess
from threading import RLock

from backend.core.config import settings
from backend.services.errors import ServiceError

PACKAGES = {
    "filesystem-workspace": "@modelcontextprotocol/server-filesystem",
    "mcp-memory": "@modelcontextprotocol/server-memory",
    "mcp-sequential-thinking": "@modelcontextprotocol/server-sequential-thinking",
}
VERSION = "2026.8.31"
_install_lock = RLock()


def package_configuration(package_id: str) -> dict:
    package = PACKAGES.get(package_id)
    if package is None:
        raise ServiceError("Unknown managed Tool package")
    node, npm = shutil.which("node"), shutil.which("npm")
    if not node or not npm:
        raise ServiceError("The Studio server needs its bundled Node.js runtime")
    root = settings.artifact_store_root.parent / "tool-packages"
    prefix = root / "installed" / package_id / VERSION
    executable = prefix / "node_modules" / package / "dist" / "index.js"
    marker = prefix / ".installed"
    with _install_lock:
        if not executable.is_file() or not marker.is_file():
            prefix.mkdir(parents=True, exist_ok=True)
            try:
                subprocess.run([npm, "install", "--prefix", str(prefix), "--ignore-scripts",
                                "--no-audit", "--no-fund", "--cache", str(root / "npm-cache"), "--save-exact", f"{package}@{VERSION}"],
                               check=True, timeout=180, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                raise ServiceError("Tool package download failed. Check the Studio server internet connection and try again.") from None
            if not executable.is_file():
                raise ServiceError("Installed Tool package is missing its executable")
            marker.write_text(VERSION)
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    args = [str(executable)]
    env = {}
    if package_id == "filesystem-workspace":
        args.append(str(workspace.resolve()))
    elif package_id == "mcp-memory":
        env["MEMORY_FILE_PATH"] = str((root / "memory.jsonl").resolve())
    else:
        env["DISABLE_THOUGHT_LOGGING"] = "true"
    return {"command": node, "args": args, "env": env, "timeout": 30,
            "catalog_package_id": package_id, "package_version": VERSION}
