"""Backend regression tests for Phase 2 UI/Chat/Teams bugfixes:
- Deleted-tree historical chats remain readable in read-only mode via GET /api/workspace/chats/{id}
  (while POST messages stays blocked, and revoked-access existing trees still return 404).
- Stale 'running' assistant messages on deleted-tree chats normalize to 'unavailable' on read.
"""

from uuid import uuid4

from backend.api import chats
from backend.models.auth import User
from backend.models.chat import ChatSession
from backend.models.tree import Tree, TreeVersion
from backend.services.auth_service import AuthService


def _make_user(db, *, is_admin=True):
    uname = f"p2_user_{uuid4().hex[:8]}"
    user = User(
        id=str(uuid4()),
        username=uname,
        username_key=uname,
        password_hash="not-a-real-hash",
        is_admin=is_admin,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def test_deleted_tree_chat_is_readable_readonly_with_normalized_messages(database):
    db = database
    user = _make_user(db, is_admin=True)
    room = ChatSession(
        id=str(uuid4()),
        user_id=user.id,
        tree_id=None,
        assistant_json=None,
        title="Legacy Deleted Tree Chat",
        messages_json=[
            {"id": "u1", "role": "user", "status": "completed", "text": "Old question"},
            {"id": "a1", "role": "assistant", "status": "running", "run_id": str(uuid4()), "text": ""},
        ],
    )
    db.add(room)
    db.commit()

    # Listing marks it available=False and read_only=True
    listing = chats.list_sessions(db, user, 0, "", False)
    assert len(listing["items"]) == 1
    assert listing["items"][0]["available"] is False
    assert listing["items"][0]["read_only"] is True

    # Reading with allow_deleted_tree=True succeeds for the owner
    owned_room = chats.owned(db, user, room.id, allow_deleted_tree=True, lock=False)
    view = chats.read(owned_room, db)
    assert view["read_only"] is True
    assert view["available"] is False
    assert view["messages"][0]["text"] == "Old question"
    assert view["messages"][1]["status"] == "unavailable"

    # Writing (default allow_deleted_tree=False) is still rejected
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc_info:
        chats.owned(db, user, room.id)
    assert exc_info.value.status_code == 404


def test_revoked_existing_tree_chat_still_blocks_read_access(database):
    db = database
    user = _make_user(db, is_admin=False)
    tree = Tree(id=str(uuid4()), name="Restricted Team", status="ready")
    ver = TreeVersion(id=str(uuid4()), tree_id=tree.id, version_number=1, status="ready")
    tree.current_version_id = ver.id
    room = ChatSession(
        id=str(uuid4()),
        user_id=user.id,
        tree_id=tree.id,
        assistant_json=None,
        title="Revoked Team Chat",
        messages_json=[],
    )
    db.add_all([tree, ver, room])
    db.commit()

    import pytest
    from fastapi import HTTPException
    # Even with allow_deleted_tree=True, a still-existing tree without access remains 404
    with pytest.raises(HTTPException) as exc_info:
        chats.owned(db, user, room.id, allow_deleted_tree=True, lock=False)
    assert exc_info.value.status_code == 404


def test_accessible_trees_includes_ready_draft_and_own_conversation_teams(database):
    db = database
    user = _make_user(db, is_admin=True)
    t_ready = Tree(id=str(uuid4()), name="Ready Team", status="ready")
    t_draft = Tree(id=str(uuid4()), name="Draft Team", status="draft")
    t_conv = Tree(id=str(uuid4()), name="Chat Team", status="ready", conversation_owner_id=user.id)
    db.add_all([t_ready, t_draft, t_conv])
    db.commit()

    visible_ids = {t.id for t in AuthService(db).accessible_trees(user)}
    assert {t_ready.id, t_draft.id, t_conv.id}.issubset(visible_ids)
