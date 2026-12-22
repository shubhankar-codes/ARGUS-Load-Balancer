# ARGUS — progress-aware HTTP routing and guarded Double DQN

ARGUS is a final-year-project testbed with five HTTP workers, a FastAPI router,
PyTorch agent, Redis, Prometheus and Grafana. It runs on CPU. Workers have
configurable concurrency and changing service speeds using controlled async
delays, not a physical CPU workload benchmark.

**Default Docker Compose stack (v5).** It fixes confirmed observation defects behind unreliable
routing estimates and tests a conservative learned policy against a **stronger**
telemetry heuristic. See [V5.md](V5.md) for diagnosis, selection, methodology and
complete results, and [RUN_LOCAL.md](RUN_LOCAL.md) for startup and replication.
Earlier negative v4 results and both infrastructure-aborted v5 attempts remain
preserved. No performance superiority is assumed from a larger network.

## Quick start with trained models

Install Docker with Compose v2 and start the engine. Both compact checkpoints
are regular Git files. No GPU, separate model download or training run is required.

```sh
git clone https://github.com/shubhankar-codes/ARGUS-Load-Balancer.git
cd ARGUS-Load-Balancer
docker compose up --build -d
./v7/start.sh
```

The two stacks can run independently. For the [exam portal](v7/README.md)
alone, run just `./v7/start.sh` after cloning. Allow the database and workers
to initialize, then open [ARGUS](http://localhost:18700) or
[NGINX](http://localhost:18701) and enter **CS0001** with demo code **2026**.
Use [replay controls](http://localhost:18702) and [portal Grafana](http://localhost:13700/d/argus7)
for a live comparison. Stop the portal with `docker compose -f v7/compose.yaml down`.

| Service | Bundled checkpoint | Verified policy fingerprint |
|---|---|---|
| Default testbed | `gpu_agent/argus-v5.pt` | `c87945655157b9e73ee0a405d702fd182c2d04d5f798c3dc1b500caa655e575c` |
| v7 exam portal | `v7/argus-v6.pt` | `ab0e95ee62f95a24dcfdd467b9903c6c5dc16a40745a3acc2b66bcc60b950a13` |

The policy fingerprints cover the trained network and routing settings.
The compact files omit the original replay buffers and random generator state.
An existing default model volume retains its saved weights. See [the run guide](RUN_LOCAL.md)
for verification. Historical benchmark exports are separate from this checkout.

## Root-cause fixes

V4 hid active-job progress and clamped faster-than-normal service ratios to one.
Different remaining-service states therefore looked identical to the network.
A controlled HTTP probe reduced prediction error from 221ms to 7ms using the
same observation after the progress fix; this is a mechanism test, not an
unseen routing benchmark. Faithful v4 simulator/HTTP replay also showed a
transfer gap; simply scaling its correction was not a reliable cure.

Workers now publish measured active ages, FIFO queued work and fast/slow service
statistics. The shared encoder estimates remaining slot availability and adds
causal two-second traffic history. The fixed telemetry control uses the same
progress-aware FIFO estimate. Neither policy gets fault schedules, injected
factors, epochs, scenario names or future jobs.

The learned policy uses five Double DQN heads and eight-step counterfactual
returns. Cost units and action-contrast targets are consistent. An alternative
must pass an ensemble-disagreement threshold and a predicted immediate-regret
envelope; otherwise ARGUS explicitly uses the heuristic. With one permitted
action it skips the unnecessary model call. Learned/guarded/unique decisions
are recorded separately. These guards are not formal no-regression guarantees.

## Prospective comparison

The frozen v5 model was selected on independent simulation validation and passed
separate six-case HTTP development validation. No gradient updates used HTTP
validation or test requests. The complete final file has twelve fresh paired
traffic/fault cases, four per category, 48 trials and 15,088 requests (3,772 per
policy). All policies receive identical scheduled inputs and service conditions
within a case, with complete four-position order rotation.

The dedicated load generator runs in the workers' Docker clock domain. Two
host-controller attempts stopped at strict clock guards and are retained as
partial evidence. Fresh primary seeds were generated after the same policy was
frozen, with no outcome-based tuning. Report every case, failures, mean/p99,
paired latency/timeout cost, mean case p95, learned participation and uncertainty.
Twelve cases in one controlled testbed do not establish production superiority
or the necessity of pure RL.

## Default testbed ports

A fresh clone uses [router health](http://localhost:8010/health),
[model stats](http://localhost:9000/stats), [Prometheus](http://localhost:9090/targets)
and [Grafana](http://localhost:3000). Use `.env.example` to customize host ports.

Grafana uses `admin` / `argus123` on a fresh volume. Previous version dashboards are archived.
The optional Compose `benchmark` profile builds an independent evaluation image;
normal application startup does not generate benchmark traffic. Results are
exported from Docker-managed storage; see the run guide for the full commands.

## Main files

- `common.py`: shared 90-value causal encoder and latency/timeout reward.
- `backend/main.py`: real HTTP service slots, progress observations and controls.
- `router/main.py`: four policies, reservations, guarded inference and metrics.
- `gpu_agent/main.py`: five-head Double DQN and frozen inference.
- `gpu_agent/train_v5.py`, `simulator_v5.py`: counterfactual training and jittered dynamics.
- `scripts/probe_progress_v5.py`: reproducible controlled HTTP root-cause probe.
- `scripts/benchmark_v5.py`, `audit_v5.py`, `report_v5.py`: full comparison and evidence.
- `monitoring/benchmark.Dockerfile`: separate shared-clock load generator.
- `experiments/v5-unseen-container.json`: frozen primary arrivals/work/faults.
- `tests/`: 34 model/stack and clock-discontinuity checks.

Historical methods: [v4](V4.md), [v3](V3.md), [v2](RETRAINING.md).
Use each preserved version bundle for its compatible code and checkpoint.


## V5 results against the telemetry heuristic

The 2.65% figure measures the change in the combined latency and failure
cost in the default testbed. The v7 portal uses the fine-tuned v6 checkpoint
and compares against NGINX least connections in a separate experiment.

Across all twelve paired cases, ARGUS's mean case cost was **2.65% higher**
than the strengthened telemetry heuristic. Mean case p95 was **2.00% higher**.
Failures were **27 versus 26**, with 3,772 requests per policy.
Cost and latency are separate outcomes; the cost includes a timeout penalty.

| Policy | Mean case cost | Mean case p95 (s) | Failures / requests |
|---|---:|---:|---:|
| Round robin | 4.3421 | 5.016 | 825 / 3772 |
| Least connections | 2.4620 | 4.292 | 191 / 3772 |
| ARGUS v5 | 2.0146 | 3.183 | 27 / 3772 |
| Telemetry heuristic | 1.9626 | 3.121 | 26 / 3772 |

The ARGUS-minus-heuristic paired mean cost difference was
0.05195, with category-stratified 95% bootstrap interval
[-0.03568, 0.14687].
The p95 difference was 62.4ms, interval
[-12.5, 143.0]ms.
Negative favors ARGUS. Intervals spanning zero do not establish a consistent advantage.

ARGUS made **422 learned overrides / 3772 requests**;
2346 decisions used the explicit heuristic guard and
1004 used the equivalent unique-action fast path.
An override is an accepted prediction, not proof that the individual action helped.
The checkpoint, gate and all routing code remained unchanged through the primary run.
No new tuning or selection used these outcomes. Thirty-four regression checks and
an independent audit of all 15,088 request rows passed.

This tests incremental value of a hybrid DQN policy in this workload family;
shared progress/speed fixes also improve the heuristic. It does not establish that
RL is necessary or superior on production CPU/network workloads. All twelve
cases, including losses, are included in the paired chart and raw CSV.


### Remaining limitation and timing check

The confirmed observation defects are fixed, but the learned correction still
did not transfer its development-validation advantage to these fresh cases.
This run therefore does **not** demonstrate DQN value over the strengthened
heuristic. The improved shared estimator also benefits that control. The exact
cause of each residual learned loss is not established by this aggregate test.

As a post-hoc timing sensitivity, using wire latency after subtracting generator
dispatch delay leaves mean case cost 2.649% higher for ARGUS. This does not
reconstruct ideal scheduled arrivals or undo their queueing effects. The primary
result retains every request and all twelve cases; see
`dispatch-timing-diagnostic.json` for the raw diagnostic. No policy was retuned.
