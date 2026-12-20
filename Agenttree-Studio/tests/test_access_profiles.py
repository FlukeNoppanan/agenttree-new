"""Workflow bundles preserve explicit Tree scope and resource/owner boundaries."""
import pytest
from backend.schemas.auth import ACCESS_PROFILES, CreateUserRequest, UpdateUserRequest
from backend.models.auth import User, UserPermission
from backend.services.auth_service import AuthService
from tests.test_public_api import clients, make_tree  # noqa: F401
from tests.test_user_workspace import member
from tests.test_runs import runtime_tree
from backend.services.tree_service import TreeService

@pytest.mark.parametrize('profile', ACCESS_PROFILES)
def test_profile_expands_server_side_on_create_and_partial_update(profile):
    create = CreateUserRequest(username='member',password='Temporary-password-2026',access_profile=profile)
    update = UpdateUserRequest(access_profile=profile)
    assert set(create.permissions) == set(ACCESS_PROFILES[profile])
    assert set(update.permissions) == set(ACCESS_PROFILES[profile])
    assert update.allowed_tree_ids is None and update.tree_access_mode is None
    with pytest.raises(ValueError):
        UpdateUserRequest(access_profile=profile,permissions=['manage_secrets'])

def test_admin_only_profile_catalog_and_complete_chat_without_resource_access(clients, monkeypatch):
    admin, user, factory = clients
    assert {p['id']:p['permissions'] for p in admin.get('/api/users/access-profiles').json()['profiles']} == ACCESS_PROFILES
    with factory() as db:
        tree,_,_ = runtime_tree(db)
        assert TreeService(db).validate(tree.id,mark_ready=True).valid
        allowed=tree.id
    hidden,_ = make_tree(factory,'Other Tree')
    account=member(admin,user,'profile-user',[allowed],[])
    assert user.get('/api/workspace/catalog').json()['access_status'] == 'use_permission_required'
    assert user.get('/api/users/access-profiles').status_code == 403
    updated=admin.put('/api/users/'+account['id'],json={'access_profile':'chat'})
    assert updated.status_code == 200
    assert updated.json()['permissions']==['use_trees']
    assert updated.json()['allowed_tree_ids']==[allowed]
    catalog=user.get('/api/workspace/catalog').json()
    assert catalog['access_status']=='ready'
    assert [t['id'] for t in catalog['trees']]==[allowed]
    assert user.get('/api/me/trees').status_code==200
    for url in ['/api/secrets','/api/providers','/api/tools','/api/trees','/api/runs','/api/users']:
        assert user.get(url).status_code==403
    room=user.post('/api/workspace/chats',json={'tree_id':allowed})
    assert room.status_code==201,room.text
    assert user.post('/api/workspace/chats',json={'tree_id':hidden}).status_code==404
    assert user.get('/api/workspace/chats/'+room.json()['id']).status_code==200
    assert admin.get('/api/workspace/chats/'+room.json()['id']).status_code==404
    assert user.get('/api/auth/tokens').status_code==200
    admin.put('/api/users/'+account['id'],json={'permissions':[]})
    assert user.get('/api/workspace/catalog').json()['access_status']=='use_permission_required'
    assert user.get('/api/workspace/chats/'+room.json()['id']).status_code==404
    assert user.get('/api/auth/tokens').status_code==403

def test_profiles_replace_actions_but_keep_scope_and_custom_permissions(clients):
    admin,user,factory=clients
    allowed,_=make_tree(factory,'Assigned')
    hidden,_=make_tree(factory,'Hidden')
    account=member(admin,user,'reviewer',[allowed],['manage_secrets'])
    developer=admin.put('/api/users/'+account['id'],json={'access_profile':'developer'})
    assert developer.status_code==200,developer.text
    assert set(developer.json()['permissions'])==set(ACCESS_PROFILES['developer'])
    assert developer.json()['allowed_tree_ids']==[allowed] and not developer.json()['is_admin']
    assert user.get('/api/trees/'+allowed).status_code==200
    assert user.get('/api/trees/'+hidden).status_code==403
    assert user.get('/api/secrets').status_code==403
    reviewer=admin.put('/api/users/'+account['id'],json={'access_profile':'auditor'})
    assert reviewer.json()['permissions']==['view_executions']
    assert user.get('/api/trees/'+allowed).status_code==403
    assert user.get('/api/me/trees').status_code==403
    assert user.get('/api/workspace/catalog').json()['trees']==[]
    custom=admin.put('/api/users/'+account['id'],json={'permissions':['manage_trees_agents']})
    assert custom.json()['permissions']==['manage_trees_agents']
    assert user.get('/api/workspace/catalog').json()['access_status']=='use_permission_required'
    invalid=admin.put('/api/users/'+account['id'],json={'access_profile':'chat','permissions':['manage_secrets']})
    assert invalid.status_code==422
    assert user.get('/api/auth/me').json()['permissions']==['manage_trees_agents']

def test_catalog_explains_empty_scope_and_unready_tree_without_leaking_ungranted_names(clients):
    admin,user,factory=clients
    hidden,_=make_tree(factory,'Hidden confidential Tree',ready=False)
    account=member(admin,user,'no-scope',[],['use_trees'])
    data=user.get('/api/workspace/catalog').json()
    assert data['access_status']=='no_tree_grants' and data['trees']==[]
    admin.put('/api/users/'+account['id'],json={'allowed_tree_ids':[hidden]})
    data=user.get('/api/workspace/catalog').json()
    assert data['access_status']=='trees_not_ready'
    assert [t['id'] for t in data['trees']]==[hidden]
