"""Summarize an audited v7 three-route replay using schedules as the units."""
import csv
import itertools
import json
import statistics
import sys
from pathlib import Path


def paired(audit):
    result = {}
    for metric in ("mean_ms", "p95_ms"):
        enabled = audit["ARGUS"]
        disabled = audit["Telemetry"]
        differences = [b[metric]-a[metric] for a,b in zip(enabled["trials"],disabled["trials"])]
        assert len(differences) == 6
        # Enumerate all 64 paired sign flips. Descriptive sensitivity check
        # under independent, symmetric schedule differences around zero.
        permutations = [sum(x*s for x,s in zip(differences,signs))
                        for signs in itertools.product((-1,1),repeat=6)]
        result[metric] = dict(
            pooled_savings_pct=100*(1-enabled[metric]/disabled[metric]),
            wins=sum(d>0 for d in differences),
            ties=differences.count(0),
            savings_ms=differences,
            mean_savings_ms=statistics.mean(differences),
            median_savings_ms=statistics.median(differences),
            two_sided_sign_flip_p=sum(abs(p)>=abs(sum(differences)) for p in permutations)/64)
    return result


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    audit = json.loads((folder/"audit.json").read_text())
    result = paired(audit)
    (folder/"paired.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
    with (folder/"matched.csv").open("w",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["schedule","policy","mean_ms","p95_ms","overrides","failed","peak_workers","ready_worker_seconds"])
        for i in range(6):
            for policy in ["ARGUS","Telemetry","NGINX"]:
                t = audit[policy]["trials"][i]
                writer.writerow([i+1,policy,t["mean_ms"],t["p95_ms"],t["overrides"],t["failed"],t["peak"],t["ready_seconds"]])
