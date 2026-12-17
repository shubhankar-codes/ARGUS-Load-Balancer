"""Paired simulation ablation, with identical exogenous events for every policy."""
import csv
import json
from pathlib import Path
from statistics import mean, quantiles
import sys

import main
from simulator_v5 import QueueEnvironment


def replay(environment, policy):
    environment.reset_state()
    cursor = 0
    overrides = 0
    while environment.index < environment.length:
        state = environment.state()
        baseline = environment.heuristic(cursor)
        action = baseline if policy == "telemetry" else main.agent.decide(state, baseline)
        overrides += action != baseline
        cursor = (action + 1) % 5
        environment.step(action)
    return {
        "cost": -mean(environment.rewards),
        "p95_ms": quantiles(environment.latencies, n=100, method="inclusive")[94],
        "failures": environment.failures,
        "overrides": overrides,
    }


def compare(parent, candidate, directory):
    output = Path(directory)
    output.mkdir(exist_ok=False)
    categories = ["unequal_capacity", "temporary_slowdown", "combined"]
    suite = [(seed, categories[(seed - 983001) // 20]) for seed in range(983001, 983061)]
    policies = {"telemetry": None, "v5": parent, "v5_tighter_gate": parent, "v6": candidate}
    fingerprints = {}
    rows = []
    for policy, checkpoint in policies.items():
        if checkpoint:
            main.agent.load(checkpoint)
            if policy == "v5_tighter_gate":
                main.agent.training_metadata["burst_guard"] = {"min_rate": 10., "max_penalty_ms": 25.}
                main.agent.gate_margin = .04
            fingerprints[policy] = main.model_fingerprint()
        for seed, category in suite:
            environment = QueueEnvironment(seed, 300, category)
            scores = replay(environment, policy)
            rows.append(dict(seed=seed, category=category, policy=policy, **scores))
        print(policy, mean(r["cost"] for r in rows if r["policy"] == policy), flush=True)
    with (output / "simulation.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "policy-hashes.json").write_text(json.dumps(fingerprints, indent=2))


if __name__ == "__main__":
    compare(*sys.argv[1:])
