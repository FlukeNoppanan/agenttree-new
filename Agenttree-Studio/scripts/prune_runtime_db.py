#!/usr/bin/env python3
"""Safe retention pruning and VACUUM utility for AgentTree Core runtime.sqlite3.

Only terminal executions (completed, failed, cancelled) older than
--retention-days are eligible for pruning. Active/queued/running executions
are always preserved.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any
from urllib.parse import quote

TERMINAL_STATES = frozenset({"completed", "failed", "cancelled"})
CHILD_TABLES = ("checkpoints", "durable_events", "operation_attempts", "operations")


@dataclass(frozen=True)
class PruneReport:
    db_path: str
    dry_run: bool
    retention_days: int
    cutoff_utc: str
    vacuum_executed: bool
    executions_total: int
    executions_active_preserved: int
    executions_pruned: int
    rows_pruned_by_table: dict[str, int]
    orphan_rows_pruned_by_table: dict[str, int]
    estimated_payload_bytes_freed: int
    file_bytes_before: int
    file_bytes_after: int
    file_bytes_reclaimed: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_iso_datetime(value: Any) -> datetime | None:
    if isinstance(value, dict):
        value = value.get("$datetime")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _execution_timestamp(raw_json: str) -> datetime | None:
    try:
        decoded = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(decoded, dict):
        return None
    fields = decoded.get("fields") if isinstance(decoded.get("fields"), dict) else decoded
    for key in ("finished_at", "updated_at", "created_at"):
        ts = _parse_iso_datetime(fields.get(key))
        if ts is not None:
            return ts
    return None


def _connect(db_path: Path, *, read_only: bool) -> sqlite3.Connection:
    if read_only:
        encoded = quote(str(db_path.resolve()), safe="/:")
        conn = sqlite3.connect(f"file:{encoded}?mode=ro", uri=True, timeout=30.0)
    else:
        conn = sqlite3.connect(str(db_path.resolve()), timeout=30.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone() is not None


def _chunked(values: list[str], size: int):
    for idx in range(0, len(values), size):
        yield values[idx : idx + size]


def prune_runtime_db(
    db_path: Path | str,
    *,
    retention_days: int = 14,
    dry_run: bool = True,
    vacuum: bool = True,
    now: datetime | None = None,
    batch_size: int = 500,
) -> PruneReport:
    """Prune terminal executions older than retention_days and optionally VACUUM."""
    if not isinstance(retention_days, int) or isinstance(retention_days, bool) or retention_days < 0:
        raise ValueError("retention_days must be a non-negative integer")
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")

    resolved = Path(db_path).resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Runtime database not found: {resolved}")

    current_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = current_utc - timedelta(days=retention_days)
    size_before = resolved.stat().st_size

    conn = _connect(resolved, read_only=dry_run)
    try:
        if not _table_exists(conn, "executions"):
            raise RuntimeError(f"Database at {resolved} does not contain an 'executions' table")

        existing_child_tables = [t for t in CHILD_TABLES if _table_exists(conn, t)]
        total_executions = 0
        active_preserved = 0
        expired_ids: list[str] = []

        for exec_id, state, raw_data in conn.execute("SELECT execution_id, state, data FROM executions"):
            total_executions += 1
            if state not in TERMINAL_STATES:
                active_preserved += 1
                continue
            ts = _execution_timestamp(raw_data)
            if ts is not None and ts < cutoff:
                expired_ids.append(exec_id)

        rows_pruned: dict[str, int] = {t: 0 for t in (*existing_child_tables, "executions")}
        orphan_pruned: dict[str, int] = {t: 0 for t in existing_child_tables}
        payload_bytes = 0

        # Estimate / count rows for expired executions
        for batch in _chunked(expired_ids, batch_size):
            placeholders = ",".join("?" for _ in batch)
            for table in (*existing_child_tables, "executions"):
                cnt, data_len = conn.execute(
                    f'SELECT COUNT(*), COALESCE(SUM(LENGTH(CAST(data AS BLOB))), 0) '
                    f'FROM "{table}" WHERE execution_id IN ({placeholders})',
                    batch,
                ).fetchone()
                rows_pruned[table] += int(cnt)
                payload_bytes += int(data_len)

        # Count orphan child rows (execution_id missing from executions table)
        for table in existing_child_tables:
            cnt, data_len = conn.execute(
                f'SELECT COUNT(*), COALESCE(SUM(LENGTH(CAST(data AS BLOB))), 0) '
                f'FROM "{table}" WHERE execution_id NOT IN (SELECT execution_id FROM executions)',
            ).fetchone()
            orphan_pruned[table] = int(cnt)
            payload_bytes += int(data_len)

        vacuum_ran = False
        if not dry_run:
            if expired_ids or any(orphan_pruned.values()):
                for batch in _chunked(expired_ids, batch_size):
                    placeholders = ",".join("?" for _ in batch)
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        for table in (*existing_child_tables, "executions"):
                            conn.execute(
                                f'DELETE FROM "{table}" WHERE execution_id IN ({placeholders})',
                                batch,
                            )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
                if any(orphan_pruned.values()):
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        for table in existing_child_tables:
                            conn.execute(
                                f'DELETE FROM "{table}" WHERE execution_id NOT IN (SELECT execution_id FROM executions)',
                            )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
            if vacuum:
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.DatabaseError:
                    pass
                conn.execute("VACUUM")
                vacuum_ran = True
    finally:
        conn.close()

    size_after = resolved.stat().st_size
    reclaimed = max(0, size_before - size_after)
    return PruneReport(
        db_path=str(resolved),
        dry_run=dry_run,
        retention_days=retention_days,
        cutoff_utc=cutoff.isoformat(),
        vacuum_executed=vacuum_ran,
        executions_total=total_executions,
        executions_active_preserved=active_preserved,
        executions_pruned=len(expired_ids),
        rows_pruned_by_table=rows_pruned,
        orphan_rows_pruned_by_table=orphan_pruned,
        estimated_payload_bytes_freed=payload_bytes,
        file_bytes_before=size_before,
        file_bytes_after=size_after,
        file_bytes_reclaimed=reclaimed,
    )


def _default_db_path() -> Path:
    configured = os.getenv("AGENTTREE_STUDIO_RUNTIME_STORE")
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[1] / "data" / "runtime.sqlite3"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prune old terminal executions from AgentTree Studio runtime.sqlite3 and optionally VACUUM.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=_default_db_path(),
        help="Path to runtime.sqlite3 (default: AGENTTREE_STUDIO_RUNTIME_STORE or data/runtime.sqlite3)",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=14,
        help="Keep terminal executions newer than this many days (default: 14)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect and report eligible rows in read-only mode without modifying the database",
    )
    parser.add_argument(
        "--no-vacuum",
        action="store_true",
        help="Skip VACUUM after pruning (only applies when not using --dry-run)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary",
    )
    args = parser.parse_args(argv)
    report = prune_runtime_db(
        args.db,
        retention_days=args.retention_days,
        dry_run=args.dry_run,
        vacuum=not args.no_vacuum,
    )
    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        mode = "DRY-RUN" if report.dry_run else "PRUNED"
        print(f"[{mode}] {report.db_path}")
        print(f"  Cutoff UTC:           {report.cutoff_utc} (retention_days={report.retention_days})")
        print(f"  Executions total:     {report.executions_total:,d} (active preserved: {report.executions_active_preserved:,d})")
        print(f"  Executions eligible:  {report.executions_pruned:,d}")
        for table, count in report.rows_pruned_by_table.items():
            print(f"    - {table:20s}: {count:,d} rows")
        print(f"  Est. payload freed:   {report.estimated_payload_bytes_freed / (1024 * 1024):.2f} MiB ({report.estimated_payload_bytes_freed:,d} bytes)")
        print(f"  File size before:     {report.file_bytes_before / (1024 * 1024):.2f} MiB")
        print(f"  File size after:      {report.file_bytes_after / (1024 * 1024):.2f} MiB (reclaimed: {report.file_bytes_reclaimed / (1024 * 1024):.2f} MiB, vacuum={report.vacuum_executed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
