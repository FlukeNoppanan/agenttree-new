"""Generate tables, independent of the database, from measured JSONL and semantic JSON."""

from pathlib import Path
import csv
import json
import statistics

root = Path(__file__).resolve().parents[1]
data = root / "docs/research/retrieval-optimization"
report = root.parent / "AGENTTREE_MILLION_RECORD_OPTIMIZATION_REPORT.md"
rows = []
tables = []
for file in sorted(data.glob("*.jsonl")):
    for line in file.read_text().splitlines():
        row = json.loads(line)
        if row["stage"] in {"query", "hybrid"}:
            summary = {
                "size": row["size"],
                "method": row["method"],
                "knob": row["knob"],
                "clients": row["clients"],
                "p50_ms": row["percentiles_ms"]["50"],
                "p95_ms": row["percentiles_ms"]["95"],
                "p99_ms": row["percentiles_ms"]["99"],
                "qps": row["qps"],
                "recall50": statistics.mean(s["recall"] for s in row["samples"]),
                "stage": row["stage"],
            }
            tables.append(summary)
            for sample in row["samples"]:
                rows.append({**summary, **sample})
if rows:
    with (data / "samples.csv").open("w", newline="") as output:
        fields = list(dict.fromkeys(key for item in rows for key in item))
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

lines = [
    "| รายการ | วิธี | ef / probes | Clients | p50 ms | p95 ms | p99 ms | QPS | Recall@50 |",
    "|---:|---|---:|---:|---:|---:|---:|---:|---:|",
]
for r in tables:
    if r["size"] == 1000000 or (
        r["clients"] == 10 and r["knob"] in (4, 16, 48, 320, 640)
    ):
        method = r["method"] + (" + FTS/RRF" if r["stage"] == "hybrid" else "")
        lines.append(
            f"| {r['size']:,} | {method} | {r['knob']} | {r['clients']} | {r['p50_ms']:.1f} | {r['p95_ms']:.1f} | {r['p99_ms']:.1f} | {r['qps']:.2f} | {r['recall50']:.3f} |"
        )
if report.exists():
    text = report.read_text()
    prefix, remainder = text.split("<!-- measurements -->", 1)
    _, suffix = remainder.split("<!-- /measurements -->", 1)
    report.write_text(
        prefix
        + "<!-- measurements -->\n\n"
        + "\n".join(lines)
        + "\n\n<!-- /measurements -->"
        + suffix
    )
