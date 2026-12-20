"""Shadow native vectors and indexed bilingual lexical retrieval on PostgreSQL."""

from alembic import op

revision = "0025_native_retrieval"
down_revision = "0024_account_display_name"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    op.execute("""
        CREATE FUNCTION at_vector_1024(payload json) RETURNS public.vector
        LANGUAGE plpgsql IMMUTABLE STRICT AS $$
        DECLARE v public.vector(1024);
        BEGIN
          IF json_typeof(payload) <> 'array' THEN RETURN NULL; END IF;
          IF json_array_length(payload) <> 1024 THEN RETURN NULL; END IF;
          v := payload::text::public.vector(1024);
          IF public.vector_norm(v) > 0 THEN RETURN v; END IF;
          RETURN NULL;
        EXCEPTION WHEN data_exception THEN RETURN NULL;
        END $$""")
    op.execute("""
        CREATE FUNCTION at_search_terms(input text) RETURNS text[] LANGUAGE sql IMMUTABLE STRICT
        PARALLEL SAFE AS $$
          SELECT coalesce(array_agg(DISTINCT token ORDER BY token), ARRAY[]::text[]) FROM (
            SELECT m[1] AS token FROM regexp_matches(lower(input),'([a-z0-9]+(?:[._-][a-z0-9]+)*)','g') m
            UNION ALL
            SELECT substring(m[1] FROM i FOR 3) FROM regexp_matches(input,'([ก-๙]+)','g') m
            CROSS JOIN LATERAL generate_series(1,greatest(1,length(m[1])-2)) i
          ) tokens $$""")
    op.execute("""
        CREATE FUNCTION at_lexical_query(input text) RETURNS tsquery LANGUAGE sql IMMUTABLE STRICT
        PARALLEL SAFE AS $$
          SELECT coalesce(string_agg(quote_literal(term), ' | '),'')::tsquery
          FROM unnest(at_search_terms(input)) term $$""")
    op.execute("""
        CREATE FUNCTION at_project_embedding() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME = 'learning_knowledge' THEN
            IF TG_OP='UPDATE' THEN
              IF NEW.statement IS DISTINCT FROM OLD.statement AND NEW.embedding::text IS NOT DISTINCT FROM OLD.embedding::text THEN
                NEW.native_embedding := NULL;
                NEW.native_state := 'stale';
                RETURN NEW;
              END IF;
            END IF;
            NEW.native_embedding := CASE WHEN length(NEW.embedding->>'model')>0 AND length(NEW.embedding->>'digest')>0
              THEN at_vector_1024(NEW.embedding->'values') END;
            NEW.native_state := CASE WHEN NEW.embedding IS NULL OR json_typeof(NEW.embedding)='null' THEN 'missing'
              WHEN NEW.native_embedding IS NULL THEN 'invalid' ELSE 'ready' END;
          ELSE
            NEW.native_embedding := CASE WHEN NEW.dimensions=1024 AND length(NEW.model)>0 AND length(NEW.digest)>0
              THEN at_vector_1024(NEW.vector) END;
            NEW.native_state := CASE WHEN NEW.native_embedding IS NULL THEN 'invalid' ELSE 'ready' END;
          END IF;
          RETURN NEW;
        END $$""")
    for table, fields, key in (
        (
            "learning_embeddings",
            "vector, dimensions, model, digest",
            "case_id,model,digest",
        ),
        ("learning_knowledge", "embedding, statement", "id"),
    ):
        op.execute(
            f"ALTER TABLE {table} ADD native_embedding public.vector(1024), ADD native_state text NOT NULL DEFAULT 'pending'"
        )
        op.execute(
            f"CREATE TRIGGER at_vector_sync BEFORE INSERT OR UPDATE OF {fields} ON {table} FOR EACH ROW EXECUTE FUNCTION at_project_embedding()"
        )
        op.execute(
            f"CREATE INDEX ix_{table}_pending ON {table}({key}) WHERE native_state='pending'"
        )
    op.execute("""
        CREATE FUNCTION at_invalidate_case_vectors() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          UPDATE learning_embeddings SET native_embedding=NULL,native_state='stale' WHERE case_id=NEW.id;
          RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER at_case_changed AFTER UPDATE OF requirements ON learning_cases
        FOR EACH ROW WHEN ((OLD.requirements->>'objective') IS DISTINCT FROM (NEW.requirements->>'objective'))
        EXECUTE FUNCTION at_invalidate_case_vectors()""")
    op.execute(
        "CREATE INDEX ix_at_knowledge_fts ON learning_knowledge USING gin(array_to_tsvector(at_search_terms(statement))) WHERE status='active'"
    )
    op.execute(
        """CREATE INDEX ix_at_cases_fts ON learning_cases USING gin(array_to_tsvector(at_search_terms(requirements->>'objective'))) WHERE NOT archived"""
    )
    op.execute(
        "CREATE INDEX ix_at_knowledge_scope ON learning_knowledge(owner_id,status,expires_at)"
    )
    op.execute(
        "CREATE INDEX ix_at_case_recent ON learning_cases(owner_id,archived,updated_at DESC,id)"
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS at_case_changed ON learning_cases")
    op.execute("DROP FUNCTION IF EXISTS at_invalidate_case_vectors()")
    for name in (
        "ix_at_knowledge_fts",
        "ix_at_cases_fts",
        "ix_at_knowledge_scope",
        "ix_at_case_recent",
    ):
        op.execute(f"DROP INDEX {name}")
    for table in ("learning_embeddings", "learning_knowledge"):
        op.execute(f"DROP TRIGGER at_vector_sync ON {table}")
        op.execute(
            f"ALTER TABLE {table} DROP COLUMN native_embedding, DROP COLUMN native_state"
        )
    op.execute("DROP FUNCTION at_project_embedding()")
    op.execute("DROP FUNCTION at_vector_1024(json)")
    op.execute("DROP FUNCTION IF EXISTS at_lexical_query(text)")
    op.execute("DROP FUNCTION at_search_terms(text)")
