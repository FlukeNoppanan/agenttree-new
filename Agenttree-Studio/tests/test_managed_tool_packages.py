from pathlib import Path
from types import SimpleNamespace
import subprocess
import pytest
from sqlalchemy import select
from agenttree.tools.mcp import MCPToolDefinition
from backend.models.tool import ToolConnection
from backend.schemas.template import ToolPackageSetupRequest
from backend.services.errors import ServiceError, ToolOperationError
from backend.services.tool_catalog_service import ToolCatalogService
from backend.services.tool_service import ToolService
import backend.tools.managed_packages as managed
import backend.services.tool_catalog_service as catalog
from tests.test_tool_catalog import CatalogTestFactory, FakeMCPClient


def test_pinned_install_cached_and_filesystem_has_only_dedicated_root(tmp_path, monkeypatch):
    monkeypatch.setattr(managed, "settings", SimpleNamespace(artifact_store_root=tmp_path / "artifacts"))
    monkeypatch.setattr(managed.shutil, "which", lambda name: "/bin/" + name)
    calls = []
    def install(args, **kwargs):
        calls.append(args)
        prefix = Path(args[args.index("--prefix") + 1])
        script = prefix / "node_modules" / managed.PACKAGES["filesystem-workspace"] / "dist/index.js"
        script.parent.mkdir(parents=True); script.write_text("// fixture")
    monkeypatch.setattr(managed.subprocess, "run", install)
    first = managed.package_configuration("filesystem-workspace")
    assert managed.package_configuration("filesystem-workspace") == first
    assert len(calls) == 1
    assert "--ignore-scripts" in calls[0] and calls[0][-1].endswith("@2026.8.31")
    assert first["args"][1] == str(tmp_path / "tool-packages/workspace")
    assert first["env"] == {} and first["command"] == "/bin/node"


def test_failed_install_can_retry_without_marking_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(managed, "settings", SimpleNamespace(artifact_store_root=tmp_path / "artifacts"))
    monkeypatch.setattr(managed.shutil, "which", lambda name: "/bin/" + name)
    def fail(*args, **kwargs): raise subprocess.TimeoutExpired("npm", 180)
    monkeypatch.setattr(managed.subprocess, "run", fail)
    with pytest.raises(ServiceError, match="download failed"):
        managed.package_configuration("mcp-memory")
    assert not list(tmp_path.rglob(".installed"))
    with pytest.raises(ServiceError, match="Unknown"):
        managed.package_configuration("arbitrary-package;sh")


class ReadyClient(FakeMCPClient):
    def list_tools(self):
        assert self.connected
        return (MCPToolDefinition("read_file", "Read", {"type":"object"}),
                MCPToolDefinition("write_file", "Write", {"type":"object"}))


def test_add_installs_discovers_selects_and_reuses_existing_connection(database, monkeypatch):
    monkeypatch.setattr(catalog, "package_configuration", lambda key: {"command":"node", "args":["fixture.js"], "catalog_package_id":key, "package_version":managed.VERSION})
    service = ToolCatalogService(database, CatalogTestFactory(database, None, ReadyClient()))
    added = service.create("filesystem-workspace", ToolPackageSetupRequest())
    assert added.tool.status.value == "connected"
    assert all(item.selected for item in added.tool.discovered_tools)
    assert len(added.tool.discovered_tools) == 2
    assert service.create("filesystem-workspace", ToolPackageSetupRequest()).tool.id == added.tool.id
    assert len(database.scalars(select(ToolConnection)).all()) == 1
    with pytest.raises(ServiceError, match="custom connection"):
        service._generated("mcp-memory", ToolPackageSetupRequest(url="https://example.test"))


def test_failed_discovery_does_not_leave_a_broken_connection(database, monkeypatch):
    monkeypatch.setattr(catalog, "package_configuration", lambda key: {"command":"node", "args":["fixture.js"], "catalog_package_id":key, "package_version":managed.VERSION})
    service = ToolCatalogService(database, CatalogTestFactory(database, None, FakeMCPClient(fail=True)))
    with pytest.raises(ToolOperationError):
        service.create("mcp-memory", ToolPackageSetupRequest())
    assert database.scalars(select(ToolConnection)).all() == []


def test_legacy_manual_connection_is_preserved_when_adding_managed_package(database, monkeypatch):
    monkeypatch.setattr(catalog, "package_configuration", lambda key: {"command":"node", "args":["fixture.js"], "catalog_package_id":key, "package_version":managed.VERSION})
    factory = CatalogTestFactory(database, None, ReadyClient())
    from backend.schemas.tool import ToolCreate
    old = ToolService(database, factory).create(ToolCreate(name="Filesystem MCP", tool_type="mcp", transport_type="stdio", configuration={"command":"node", "args":["original.js"], "catalog_package_id":"filesystem-workspace"}))
    added = ToolCatalogService(database, factory).create("filesystem-workspace", ToolPackageSetupRequest())
    assert added.tool.id != old.id and added.tool.name == "Filesystem MCP (2)"
    assert ToolService(database, factory).get(old.id).configuration["args"] == ["original.js"]
