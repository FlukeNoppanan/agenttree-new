"""Additional Knowledge model generations and bounded indexing jobs."""

from alembic import op

revision = "0026_retrieval_generations"
down_revision = "0025_native_retrieval"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""CREATE TABLE learning_knowledge_vectors(
        knowledge_id varchar(36) REFERENCES learning_knowledge(id) ON DELETE CASCADE,
        model varchar(200) NOT NULL, digest varchar(100) NOT NULL, native_embedding public.vector(1024) NOT NULL,
        PRIMARY KEY(knowledge_id,model,digest))""")
    op.execute(
        "CREATE INDEX ix_at_generation ON learning_knowledge_vectors(model,digest,knowledge_id)"
    )
    op.execute("""CREATE TABLE learning_index_jobs(
        knowledge_id varchar(36) REFERENCES learning_knowledge(id) ON DELETE CASCADE,
        model varchar(200) NOT NULL, digest varchar(100) NOT NULL,
        attempts integer NOT NULL DEFAULT 0, available_at timestamptz NOT NULL DEFAULT now(),
        state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','failed')),
        PRIMARY KEY(knowledge_id,model,digest))""")
    op.execute(
        "CREATE INDEX ix_at_jobs_due ON learning_index_jobs(model,digest,available_at,knowledge_id) WHERE state='pending'"
    )
    op.execute("""CREATE FUNCTION at_invalidate_generations() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          DELETE FROM learning_knowledge_vectors WHERE knowledge_id=NEW.id;
          DELETE FROM learning_index_jobs WHERE knowledge_id=NEW.id;
          RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER at_generation_changed AFTER UPDATE OF statement ON learning_knowledge
        FOR EACH ROW WHEN (OLD.statement IS DISTINCT FROM NEW.statement)
        EXECUTE FUNCTION at_invalidate_generations()""")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER at_generation_changed ON learning_knowledge")
    op.execute("DROP FUNCTION at_invalidate_generations()")
    op.execute("DROP TABLE learning_index_jobs, learning_knowledge_vectors")
