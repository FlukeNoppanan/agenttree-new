"""Record server-generated provenance on Architect Tree versions."""

from alembic import op
import sqlalchemy as sa

revision = "0018_architect_provenance"
down_revision = "0017_dependency_event_cursors"
branch_labels = None
depends_on = None

_CURRENT_VERSION_FK = "fk_trees_current_version_id_tree_versions"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("tree_versions"):
        return
    if "architect_provenance_json" not in {
        column["name"] for column in inspector.get_columns("tree_versions")
    }:
        op.add_column("tree_versions", sa.Column("architect_provenance_json", sa.JSON(), nullable=True))

    # PostgreSQL's baseline creates tables separately, so SQLAlchemy never emits
    # the deferred use_alter foreign key. SQLite already emits it inline.
    if bind.dialect.name == "postgresql" and inspector.has_table("trees") and not any(
        key["constrained_columns"] == ["current_version_id"]
        and key["referred_table"] == "tree_versions" and key["referred_columns"] == ["id"]
        for key in inspector.get_foreign_keys("trees")
    ):
        op.create_foreign_key(
            _CURRENT_VERSION_FK, "trees", "tree_versions", ["current_version_id"], ["id"],
            ondelete="SET NULL", postgresql_not_valid=True,
        )
        dangling = bind.execute(sa.text(
            "SELECT 1 FROM trees WHERE current_version_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM tree_versions WHERE id = trees.current_version_id) LIMIT 1"
        )).scalar()
        if dangling is None:
            op.execute(f"ALTER TABLE trees VALIDATE CONSTRAINT {_CURRENT_VERSION_FK}")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if bind.dialect.name == "postgresql" and inspector.has_table("trees") and any(
        key["name"] == _CURRENT_VERSION_FK for key in inspector.get_foreign_keys("trees")
    ):
        op.drop_constraint(_CURRENT_VERSION_FK, "trees", type_="foreignkey")
    if inspector.has_table("tree_versions") and "architect_provenance_json" in {
        column["name"] for column in inspector.get_columns("tree_versions")
    }:
        op.drop_column("tree_versions", "architect_provenance_json")
