"""The consumer workspace is visible without developer grants; chat stays private."""
import io
import zipfile

from tests.test_public_api import clients, make_tree  # noqa: F401
from tests.test_runs import runtime_tree
from backend.models.run import Run
from backend.services.tree_service import TreeService


def member(admin, client, username, trees=(), permissions=()):
    response = admin.post('/api/users', json={'username': username, 'password': 'Initial-password-2026',
        'permissions': list(permissions), 'allowed_tree_ids': list(trees)})
    assert response.status_code == 201, response.text
    user = response.json()
    assert client.post('/api/auth/login', json={'username':username,'password':'Initial-password-2026'}).status_code == 200
    assert client.post('/api/auth/change-password',json={'current_password':'Initial-password-2026','new_password':'Changed-password-2026'}).status_code == 200
    return user


def test_apps_and_cli_visible_to_account_without_permissions(clients):
    admin, client, factory = clients
    member(admin, client, 'workspace_reader')
    catalog = client.get('/api/workspace/catalog')
    assert catalog.status_code == 200
    assert catalog.json()['trees'] == []
    package = client.get(catalog.json()['cli_download'])
    assert package.status_code == 200
    with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
        assert 'agenttree-cli/pyproject.toml' in archive.namelist()
        assert 'agenttree-cli/INSTALL-TH.txt' in archive.namelist()
        assert all('.env' not in name and '__pycache__' not in name for name in archive.namelist())
    assert client.post('/api/workspace/studio/runs',json={'tree_id':'denied','input':'hello'}).status_code == 403
    client.cookies.clear()
    assert client.get('/api/workspace/catalog').status_code == 401
    assert client.get('/api/workspace/downloads/cli').status_code == 401


def test_granted_tree_chat_without_developer_permissions_is_owner_scoped(clients, monkeypatch):
    admin, client, factory = clients
    with factory() as db:
        tree, _, _ = runtime_tree(db)
        assert TreeService(db).validate(tree.id, mark_ready=True).valid
        tree_id = tree.id
    hidden, _ = make_tree(factory, 'Not granted')
    user = member(admin, client, 'chat_reader', [tree_id], ['use_trees'])
    catalog = client.get('/api/workspace/catalog').json()
    assert [tree['id'] for tree in catalog['trees']] == [tree_id]
    assert catalog['trees'][0]['ready'] is True
    assert set(catalog['trees'][0]) == {'id','name','description','ready'}
    class Coordinator:
        def submit(self, factory, run_id, *, timeout_seconds=None): pass
    monkeypatch.setattr('backend.api.studio_runs.get_async_run_coordinator',lambda:Coordinator())
    denied = client.post('/api/workspace/studio/runs',json={'tree_id':hidden,'input':'hello'})
    assert denied.status_code == 404
    response = client.post('/api/workspace/studio/runs',json={'tree_id':tree_id,'input':'hello'})
    assert response.status_code == 202, response.text
    run_id = response.json()['run_id']; base=f'/api/workspace/studio/runs/{run_id}'
    assert client.get(base).json()['status'] == 'queued'
    assert client.get(base+'/events').status_code == 200
    assert client.get(base+'/artifacts').status_code == 200
    assert client.get('/api/studio/runs/'+run_id).status_code == 403
    assert client.get('/api/trees/'+tree_id).status_code == 403
    # Same granted Tree does not allow reading/cancelling another user's chat.
    for suffix in ['', '/events','/result','/artifacts','/stream']:
        assert admin.get(base+suffix).status_code == 404
    assert admin.post(base+'/cancel').status_code == 404
    assert client.post(base+'/cancel').json()['status'] == 'cancelled'
    assert client.get(base+'/result').status_code == 200
    with factory() as db:
        run = db.get(Run,run_id)
        assert run.submitted_by_user_id == user['id']
    assert admin.put('/api/users/'+user['id'],json={'allowed_tree_ids':[]}).status_code == 200
    assert client.get(base).status_code == 404


def test_missing_download_is_not_advertised(clients, monkeypatch, tmp_path):
    admin, _, _ = clients
    monkeypatch.setattr('backend.api.workspace.CLI_PACKAGE',tmp_path/'missing.zip')
    assert admin.get('/api/workspace/catalog').json()['cli_download'] is None
    assert admin.get('/api/workspace/downloads/cli').status_code == 404


def test_chat_catalog_lists_scoped_drafts_without_granting_execution(clients):
    admin, client, factory = clients
    draft, _ = make_tree(factory, "Visible draft", ready=False)
    restricted, _ = make_tree(factory, "Restricted draft", ready=False)
    member(admin, client, "scoped_team_picker", [draft], ["manage_trees_agents"])
    catalog = client.get("/api/workspace/catalog").json()
    assert catalog["trees"] == []
    assert [item["id"] for item in catalog["visible_teams"]] == [draft]
    assert catalog["visible_teams"][0]["ready"] is False
    assert restricted not in str(catalog)
    assert client.post("/api/workspace/chats", json={"tree_id": draft}).status_code == 404
