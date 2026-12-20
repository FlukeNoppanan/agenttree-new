"""Keep prior Knowledge claims when their content or eligibility changes."""

from alembic import op

revision = "0027_knowledge_history"
down_revision = "0026_retrieval_generations"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""CREATE TABLE learning_knowledge_history (
      revision_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      knowledge_id varchar(36) NOT NULL REFERENCES learning_knowledge(id) ON DELETE CASCADE,
      captured_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      statement text NOT NULL, domain varchar(64) NOT NULL, topic varchar(100) NOT NULL,
      fingerprint varchar(64) NOT NULL, status varchar(20) NOT NULL, conditions json,
      verified_at timestamptz NOT NULL, expires_at timestamptz NOT NULL
    )""")
    op.execute(
        "CREATE INDEX ix_at_history_claim ON learning_knowledge_history(knowledge_id,revision_id DESC)"
    )
    op.execute("""CREATE FUNCTION at_record_claim_history() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        INSERT INTO learning_knowledge_history
          (knowledge_id,statement,domain,topic,fingerprint,status,conditions,verified_at,expires_at)
        VALUES (OLD.id,OLD.statement,OLD.domain,OLD.topic,OLD.fingerprint,OLD.status,OLD.conditions,OLD.verified_at,OLD.expires_at);
        RETURN NEW;
      END $$""")
    op.execute("""CREATE TRIGGER at_knowledge_history BEFORE UPDATE OF statement,domain,topic,conditions,status ON learning_knowledge
      FOR EACH ROW WHEN ((OLD.statement,OLD.domain,OLD.topic,OLD.conditions::text,OLD.status)
                          IS DISTINCT FROM (NEW.statement,NEW.domain,NEW.topic,NEW.conditions::text,NEW.status))
      EXECUTE FUNCTION at_record_claim_history()""")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER at_knowledge_history ON learning_knowledge")
    op.execute("DROP FUNCTION at_record_claim_history()")
    op.execute("DROP TABLE learning_knowledge_history")
