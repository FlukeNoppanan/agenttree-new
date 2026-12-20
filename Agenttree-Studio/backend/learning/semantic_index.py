"""Use pgvector on supported PostgreSQL servers and portable cosine elsewhere."""

from math import fsum

from sqlalchemy import Float, String, cast, literal, select, text
from sqlalchemy.types import UserDefinedType

from backend.models.experience import ExperienceEmbedding


class PgVector(UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **_):
        return "public.vector"


def native_available(db):
    return db.get_bind().dialect.name == "postgresql" and db.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_extension e "
        "JOIN pg_catalog.pg_namespace n ON e.extnamespace = n.oid "
        "WHERE e.extname = 'vector' AND n.nspname = 'public')"
    ))



def cosine_scores(db, case_ids, vector):
    if not case_ids or vector is None:
        return {}
    rows = select(ExperienceEmbedding.case_id).where(
        ExperienceEmbedding.case_id.in_(case_ids),
        ExperienceEmbedding.model == vector.model, ExperienceEmbedding.digest == vector.digest,
        ExperienceEmbedding.dimensions == len(vector.values),
    )
    if native_available(db):
        stored = cast(cast(ExperienceEmbedding.vector, String), PgVector())
        query = cast(literal(str(vector.values)), PgVector())
        distance = stored.op("OPERATOR(public.<=>)", return_type=Float())(query)
        return {case_id: max(0., 1. - value) for case_id, value in db.execute(rows.add_columns(distance))}
    return {
        case_id: max(0., fsum(a * b for a, b in zip(vector.values, values, strict=True)))
        for case_id, values in db.execute(rows.add_columns(ExperienceEmbedding.vector))
    }
