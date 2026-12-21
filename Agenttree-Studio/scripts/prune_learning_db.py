#!/usr/bin/env python3
"""CLI utility to prune expired KnowledgeItems and stale candidate ExperienceCases."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.learning.maintenance import prune_learning_data


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prune expired KnowledgeItems and stale unapproved candidate ExperienceCases."
    )
    parser.add_argument(
        "--candidate-days",
        type=int,
        default=30,
        help="Prune unapproved candidate ExperienceCases older than this many days (default: 30).",
    )
    parser.add_argument(
        "--mode",
        choices=("delete", "archive"),
        default="delete",
        help="Whether to permanently delete or mark expired/stale rows archived (default: delete).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report counts without mutating the database.",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Optional SQLAlchemy database URL override (defaults to Studio configured database).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.database_url:
        eng = create_engine(args.database_url, future=True)
        factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
        try:
            with factory() as db:
                result = prune_learning_data(
                    db,
                    candidate_max_age_days=args.candidate_days,
                    mode=args.mode,
                    dry_run=args.dry_run,
                )
        finally:
            eng.dispose()
    else:
        from backend.db.session import SessionLocal
        with SessionLocal() as db:
            result = prune_learning_data(
                db,
                candidate_max_age_days=args.candidate_days,
                mode=args.mode,
                dry_run=args.dry_run,
            )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
