# Frozen ARGUS v2: capacities and temporary slowdowns

This tests the existing checkpoint, without retraining or adding inputs. The
model tensor fingerprint is f6b80d83798ff602c951b73d6fa3a9952d38035ca87ea9f0cfa1a1f258415019.
The agent source is byte-identical to the previously delivered v2 bundle;
AST checks confirm build_state, choose_baseline and compute_reward are unchanged.
The experiment identifier is used for accounting, never passed to the DQN.

## Locked cases

`experiments/conditions.json` is hashed and copied before measurement.

- unequal_capacity: worker service-slot capacities 1/2/4/2/1, without slowdowns.
- temporary_slowdown: capacities 2/2/2/2/2, worker 2 slows 4× over [12s,22s).
- combined: capacities 1/2/4/2/1, worker 3 slows 4× over [12s,22s).

Every case has ten configured service slots. These are concurrent asynchronous
service tasks in five real HTTP containers on one Mac, not different physical
CPU allocations. The service delay is controlled by `work_ms`. A slowdown
multiplies the delay of jobs **starting service** within the fixed wall-clock
interval. A job keeps its factor until completion, so a few earlier slow jobs
can finish after the recovery boundary. No server is killed or restarted to
produce the slowdown.

## Same comparison protocol

Each policy receives the exact original 350-request trace, hash
b650a5bee5e489cafbd4e0e099c0e87ab8870e9282a4dfb81f9af66beed44aad.
It contains 10s at 4 requests/s with 100ms work, 15s at 18 requests/s with
600ms work, then 10s at 4 requests/s with 100ms work. Three trials per policy
rotate RR/LC/ARGUS, LC/ARGUS/RR, ARGUS/RR/LC within each case. There are 27
trials and 9,450 offered requests. Neither failing requests nor unfavorable
trials are removed from the reported results.

The same proxy, observation work, five backends, 5s upstream timeout and 12s
client timeout apply to all policies. Client latency includes dispatch lag;
wire latency and lag are also saved separately. Throughput counts successful
responses divided by max(35s, final client response time). Later backend drain
following timeouts is recorded separately and precedes the next trial.

RR remains unweighted rotation; LC remains the unweighted count of outstanding
proxied requests, including requests queued in a worker. ARGUS uses its existing
CPU, outstanding count, last measured service time, error ratio and request-size
features. It receives no explicit capacity or fault schedule. Weighted classical
policies and additional training are outside this test; no conclusion about them
can be drawn from these comparisons.

## Verify the conditions actually took effect

Workers must be idle before their semaphore capacity or schedule can change.
Every worker acknowledges its full profile. All workers in a trial receive the
same future epoch. Client/server clock-offset estimates must stay below 250ms.
Additional observer threads sample every worker at 14s (during a fault, where
specified) and 24s (after recovery), verifying capacities and actual multipliers.
The same ten health observations per trial occur for every policy and case.
These small control/health requests are separate from the offered work trace.

Every successful response records its worker capacity, service factor and
service-start time relative to the shared epoch. Raw errors retain the router's
selected-worker header when available. Per-worker started/slowed-job counts are
saved after all queued work drains. Profiles restore to their original values
when the suite completes or encounters an error.

## Run and inspect

```sh
docker compose up --build -d
mkdir -p ../../outputs/conditions-rerun
cp experiments/conditions.json ../../outputs/conditions-rerun/plan-frozen.json
python3 scripts/benchmark_conditions.py --output ../../outputs/conditions-rerun
python3 scripts/audit_conditions.py --output ../../outputs/conditions-rerun --reference ../../outputs/comparison-v2/benchmark-results.json
```

Run without another load generator. The default reference path is for this
workspace; use `--reference` for a downloaded bundle's comparison-v2 JSON.

Open http://localhost:13000/d/argus-conditions and choose the Condition dropdown.
Top charts show mean trial p95 and mean trial throughput. Saved JSON includes
pooled percentiles, trial ranges, failure rates, 1s success-SLA counts and
steady/spike/recovery breakdowns. The CSV includes every request. Capacity and
multiplier plots retain their last observed value within each condition; their
historical pulses and the saved observer checks establish the actual timeline.
The prior v1 and homogeneous v2 dashboards are explicitly archived snapshots.

These results are a generalization test on three predeclared controlled cases,
not a search for conditions where ARGUS wins. A better result in one case does
not establish general superiority or production performance. Report both
failure rates and latency, including recovery behavior and trial variability.

The combined case intentionally slows the highest-capacity worker (worker 3),
whereas the slowdown-only case targets worker 2. These are separate stress cases,
not a factorial estimate of the interaction of capacity and the same-node fault.
The number of jobs exposed to the slowdown can differ by policy, because routing
is the behavior being measured; the wall-clock interval and multiplier are fixed.

A 5s upstream timeout does not cap the entire client-observed response time:
state collection, decision-lock wait, inference and dispatch lag occur before or
outside that upstream timer. The saved client latency can therefore exceed 5s.

## Measured results — 12 December 2026

All 27 trials completed. Each condition/policy pair has 1,050 offered requests
(three identical 350-request replays). All 9,450 request records, 135 profile
acknowledgements and 270 runtime capacity/factor observations passed audit.
Router counters match every per-worker selection and outcome. The agent source,
tensor fingerprint, 11,800 observations and 5,645 optimizer updates stayed unchanged.
Sixteen regression tests passed, including real concurrency and clock-boundary checks.


unequal_capacity:

- round_robin: 762/1050 successes; 288 failures (27.43%); pooled p95 5019.86ms; mean trial p95 5019.80ms; pooled p99 5024.01ms; successful throughput 6.387/s.
- least_connections: 1050/1050 successes; 0 failures (0.00%); pooled p95 3735.68ms; mean trial p95 3716.46ms; pooled p99 4515.74ms; successful throughput 10.000/s.
- argus: 1049/1050 successes; 1 failures (0.10%); pooled p95 3621.35ms; mean trial p95 3753.47ms; pooled p99 4227.24ms; successful throughput 9.990/s.

temporary_slowdown:

- round_robin: 909/1050 successes; 141 failures (13.43%); pooled p95 5016.99ms; mean trial p95 5016.68ms; pooled p99 5022.53ms; successful throughput 8.647/s.
- least_connections: 1011/1050 successes; 39 failures (3.71%); pooled p95 4470.41ms; mean trial p95 4450.53ms; pooled p99 5017.94ms; successful throughput 9.629/s.
- argus: 801/1050 successes; 249 failures (23.71%); pooled p95 5024.00ms; mean trial p95 5023.22ms; pooled p99 5027.33ms; successful throughput 6.993/s.

combined:

- round_robin: 705/1050 successes; 345 failures (32.86%); pooled p95 5020.35ms; mean trial p95 5020.29ms; pooled p99 5023.83ms; successful throughput 5.909/s.
- least_connections: 864/1050 successes; 186 failures (17.71%); pooled p95 5018.41ms; mean trial p95 5018.37ms; pooled p99 5022.42ms; successful throughput 8.109/s.
- argus: 668/1050 successes; 382 failures (36.38%); pooled p95 5160.86ms; mean trial p95 5362.96ms; pooled p99 6139.28ms; successful throughput 5.670/s.

Interpretation:

- Unequal capacities: ARGUS is much better than plain RR. Against LC, it has one
  failure versus none, essentially identical mean latency, and mixed tail results.
  ARGUS has lower pooled p95 (3.62s vs 3.74s), but higher mean trial p95 (3.75s vs
  3.72s) and a wider trial range. These aggregations are different; do not choose
  whichever favors a preferred conclusion. This is not a consistent dominance.
- Temporary slowdown: ARGUS is worse than both baselines on failures, throughput
  and overall tail latency. It selected the affected worker 312 times, compared
  with LC's 145 and RR's 210. Its recovery phase succeeded on 39/120 requests,
  versus LC's 120/120 and RR's 108/120.
- Combined case: ARGUS has more failures and worse tail latency than both
  baselines. Its recovery phase succeeds on 23/120 requests, versus LC's 111/120
  and RR's 72/120.

Least-Connections has the fewest failures and highest successful throughput in
all three conditions. It does not dominate every possible metric (for example,
RR has more sub-second successes in some fault cases); full results are retained.
The frozen checkpoint does not demonstrate an advantage over LC and generalizes
poorly to the tested transient faults. This is an observed limitation, not proof
that all reinforcement-learning load balancers must fail.

The existing model has no explicit capacity input and no new fault training.
It uses raw last service time and current proxy outstanding counts; those inputs
can omit important context such as job-size-normalized service speed and remote
work still queued after client timeouts. These are candidate design improvements,
not causes established in isolation by this test. No new features, retraining or
fallback were added to make the checkpoint win during this evaluation.

All five runtime profiles were restored to two slots and multiplier one. The
trained model remains frozen for repeatable normal demos. Completed-trial result
gauges and saved records remain available. The original experiments and models
are preserved separately.

Artifacts include conditions-summary.csv, all per-request rows, the complete
plan/acknowledgements/observations, model checkpoint, controller restoration,
per-worker router counters and training-source preflight hashes. Grafana's top
panels use mean trial p95/throughput; JSON and CSV also include pooled values.

## Restore and repeat from the downloaded bundle

The bundle includes `conditions-v2/evaluation-start-checkpoint.pt`. It contains
the exact starting weights and tie-breaking RNG state used for this suite. From
the extracted ARGUS-Load-Balancer directory:

```sh
docker compose up --build -d
docker compose cp ../conditions-v2/evaluation-start-checkpoint.pt gpu-agent:/app/model_weights/model-v2.pt
docker compose restart gpu-agent
# Wait for http://localhost:19000/stats and verify the frozen fingerprint above.
mkdir -p ../conditions-rerun
cp experiments/conditions.json ../conditions-rerun/plan-frozen.json
python3 scripts/benchmark_conditions.py --reference ../comparison-v2/benchmark-results.json --output ../conditions-rerun
python3 scripts/audit_conditions.py --output ../conditions-rerun --reference ../comparison-v2/benchmark-results.json
```

Use a new output directory for each repetition so the original results remain
intact. Current container configuration starts the agent in frozen evaluation
mode. All worker profiles restore when the suite ends.
