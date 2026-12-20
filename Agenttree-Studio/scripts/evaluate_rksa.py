"""Run labelled score fixtures against the production RKSA gate.

Run with PYTHONPATH=. python scripts/evaluate_rksa.py. Model quality and external
research frequency require independent runtime and human evaluation.
"""
from decimal import Decimal
import csv
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from backend.learning.rksa import Criterion, Mapping, Requirement, Specification, evaluate

ROOT = Path(__file__).resolve().parents[1] / "phase_6_2_akaa_reports" / "evidence"


def specification(case):
    requirements = []
    mappings = []
    for index, (weight, level) in enumerate(zip(case["weights"], case["scores"], strict=True)):
        key = f"{case['id']}-{index}"
        criteria = tuple(Criterion(id=f"{key}-{n}", kind="capability", description=f"Acceptance criterion {n}")
                         for n in range(2))
        requirements.append(Requirement(id=key, description=case["note"], domain=case["domain"], topic=case["domain"],
            priority="critical" if index in case["critical"] else "required", weight=weight, criteria=criteria))
        for criterion in criteria[:int(level*2)]:
            mappings.append(Mapping(requirement_id=key, criterion_id=criterion.id, evidence_id=f"verified-{key}",
                                    disposition="supported", reason="labelled_fixture"))
        if index == case.get("conflict"):
            mappings.append(Mapping(requirement_id=key, criterion_id=criteria[0].id, evidence_id=f"conflict-{key}",
                                    disposition="contradiction", reason="labelled_fixture"))
    return Specification(objective=case["note"], domains=(case["domain"],), requirements=tuple(requirements)), mappings


def divide(left, right):
    return left / right if right else None


def metrics(rows):
    tp, fp, tn, fn = [sum(row["prediction"] is p and row["label"] is label for row in rows)
                      for p, label in ((True, True), (True, False), (False, False), (False, True))]
    return {"n":len(rows), "tp":tp, "fp":fp, "tn":tn, "fn":fn, "precision":divide(tp,tp+fp), "recall":divide(tp,tp+fn),
            "f1":divide(2*tp,2*tp+fp+fn), "accuracy":divide(tp+tn,len(rows)),
            "false_sufficiency_rate":divide(fp,fp+tn), "unnecessary_research_rate":divide(fn,tp+fn),
            "median_gate_us":round(median(row["gate_us"] for row in rows), 2)}


def main():
    cases = json.loads((ROOT/"rksa-fixtures.json").read_text())
    raw = []
    for case in cases:
        spec, mappings = specification(case)
        for threshold in (70, 80, 90, 95, 100):
            samples = []
            for _ in range(40):
                start = perf_counter_ns()
                decision = evaluate(spec, mappings, threshold)
                samples.append((perf_counter_ns()-start)/1000)
            row = {"id":case["id"], "split":case["split"], "threshold":threshold, "label":case["label"],
                   "coverage":decision.coverage, "prediction":decision.sufficient, "reasons":list(decision.reasons),
                   "critical_met":decision.critical_met, "critical_total":decision.critical_total,
                   "contradiction_gate":decision.contradiction_gate, "gate_us":median(samples)}
            raw.append(row)
    summary = [{**{"split": split, "threshold": threshold},
                **metrics([row for row in raw if row["split"] == split and row["threshold"] == threshold])}
               for split in ("calibration","held_out") for threshold in (70,80,90,95,100)]
    ablation = []
    for case in cases:
        if case["split"] == "held_out":
            spec, mappings = specification(case)
            result = evaluate(spec, mappings, 90)
            percentage = sum(Decimal(str(w))*Decimal(str(score)) for w,score in zip(case["weights"],case["scores"]))
            prediction = 100*percentage/sum(case["weights"]) >= 90
            ablation.append({"id":case["id"], "label":case["label"], "prediction":prediction,
                             "rksa_prediction":result.sufficient})
    (ROOT/"rksa-raw.json").write_text(json.dumps({"decisions":raw,"aggregate_only_held_out":ablation},indent=2)+"\n")
    (ROOT/"rksa-summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    with (ROOT/"rksa-summary.csv").open("w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
