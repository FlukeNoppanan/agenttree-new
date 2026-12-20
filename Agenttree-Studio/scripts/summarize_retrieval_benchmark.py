"""Export raw rows and tables used by the Thai research report."""
import csv
import json
import math
import random
import statistics
from pathlib import Path

studio=Path(__file__).resolve().parents[1]
evidence=studio/"docs/research/million-record/evidence"
report=studio.parent/"AGENTTREE_MILLION_RECORD_RETRIEVAL_MASTER_REPORT.md"


def summarize():
    data=[json.loads(line) for line in (evidence/"scale.jsonl").read_text().splitlines() if line]
    samples=[dict(size=r["size"],ef=r["ef_search"],**s) for r in data if r["stage"]=="query" for s in r["samples"]]
    with (evidence/"scale-samples.csv").open("w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=["size","ef","query_id","tenant","ms","recall","returned"])
        writer.writeheader()
        writer.writerows(samples)
    lines=["| จำนวนเวกเตอร์ | ef_search | p50 ms | p95 ms | p99 ms | QPS | Recall@50 [bootstrap 95%] |","|---:|---:|---:|---:|---:|---:|---|"]
    for r in data:
        if r["stage"]!="query": continue
        t=r["percentiles_ms"]
        scores=[s["recall"] for s in r["samples"]]
        rng=random.Random(417)
        means=sorted(statistics.mean(rng.choices(scores,k=len(scores))) for _ in range(1000))
        lines.append(f"| {r['size']:,} | {r['ef_search']} | {t['50']:.1f} | {t['95']:.1f} | {t['99']:.1f} | {r['qps']:.1f} | {statistics.mean(scores):.3f} [{means[24]:.3f}, {means[974]:.3f}] |")
    lines+=["","| จำนวน | Heap/TOAST GB | HNSW GB | เวลาสร้าง HNSW วินาที | Exact p50 / p95 ms (หนึ่ง client) |","|---:|---:|---:|---:|---:|"]
    for r in data:
        if r["stage"]!="insert": continue
        size=r["size"]
        values=sorted(v["ms"] for v in data if v["stage"]=="exact" and v["size"]==size)
        build=next((v for v in data if v["stage"]=="build" and v["size"]==size),None)
        b=f"{build['index_bytes']/1e9:.3f} | {build['seconds']:.1f}" if build else "ยังไม่ได้วัด | ยังไม่ได้วัด"
        timing=f"{statistics.median(values):.1f} / {values[math.ceil(.95*len(values))-1]:.1f}" if values else "—"
        lines.append(f"| {size:,} | {r['table_bytes']/1e9:.3f} | {b} | {timing} |")
    partitions=evidence/"partitioned.jsonl"
    if partitions.exists():
        records=[json.loads(line) for line in partitions.read_text().splitlines() if line]
        finished=[r for r in records if r["stage"]=="build_complete"]
        if finished:
            shards=[r for r in records if r["stage"]=="partition"]
            lines+=["",f"HNSW halfvec แบบแบ่งส่วนสร้างสำเร็จ {len(shards)} partitions รวม {sum(r['records'] for r in shards):,} รายการ ขนาดดัชนีรวม {sum(r['index_bytes'] for r in shards)/1e9:.3f} GB เวลารวมคัดลอกและสร้าง {finished[0]['wall_seconds']:.1f} วินาที",
                    "", "| หนึ่งล้านรายการ แบบแบ่งส่วน | p50 ms | p95 ms | p99 ms | QPS | Recall@50 |","|---:|---:|---:|---:|---:|---:|"]
            for r in records:
                if r["stage"]=="query":
                    t=r["percentiles_ms"]
                    lines.append(f"| ef={r['ef_search']} | {t['50']:.1f} | {t['95']:.1f} | {t['99']:.1f} | {r['qps']:.1f} | {statistics.mean(v['recall'] for v in r['samples']):.4f} |")
    quality=json.loads((evidence/"quality.json").read_text())["quality"]
    lines+=["","| วิธี | คำถาม | nDCG@10 | Recall@1 |","|---|---:|---:|---:|"]
    for method in dict.fromkeys(r["method"] for r in quality):
        rows=[r for r in quality if r["method"]==method]
        lines.append(f"| {method} | {len(rows)} | {statistics.mean(r['ndcg10'] for r in rows):.3f} | {statistics.mean(r['rank']==1 for r in rows):.3f} |")
    h=evidence/"hybrid.jsonl"
    if h.exists():
        for row in map(json.loads,h.read_text().splitlines()):
            if row["stage"]=="hybrid":
                t=row["percentiles_ms"]
                lines+=["",f"ชุดผสม 1M แบบ sequential ในตัววัด 10 clients ได้ p50 {t['50']:.1f}, p95 {t['95']:.1f}, p99 {t['99']:.1f} ms และ {row['qps']:.1f} QPS"]
    start,end="<!-- measured:start -->","<!-- measured:end -->"
    prefix,rest=report.read_text().split(start,1)
    _,suffix=rest.split(end,1)
    report.write_text(prefix+start+"\n\n"+"\n".join(lines)+"\n\n"+end+suffix)


if __name__=="__main__":
    summarize()
