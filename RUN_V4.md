# Run ARGUS v4 locally

V4 is an evaluated experimental model: on the fresh held-out suite it had worse
primary cost and mean case p95 than the telemetry heuristic, despite six fewer
failures. See [V4.md](V4.md) for the full outcome.

Requires Docker Desktop (engine running), Docker Compose and host Python 3.11+.
No GPU is required. The backend is a real HTTP service with controlled asynchronous
service delays and configurable concurrency; it is not a CPU workload benchmark.

## Start this repaired checkout

Run from the directory containing `docker-compose.yml`:

```sh
docker compose up --build -d
docker compose ps
```

The included local `.env` uses router **18010**, agent **19000**, workers
**18001–18005**, Prometheus **19090** and Grafana **13000**, avoiding another stack
on this machine. Without `.env`, defaults are 8010/9000/8001–8005/9090/3000.
Use `.env.example` to configure host ports; internal Docker ports stay unchanged.

```sh
curl -f http://localhost:18010/health
curl -f http://localhost:19000/stats
```

## Restore the evaluated model on a fresh installation

The v4 bundle includes the checkpoint used at the start of the unseen evaluation.
Compose starts in frozen evaluation mode, but a fresh model volume has random
weights until this checkpoint is restored. From the bundled `work/ARGUS-Load-Balancer`:

```sh
docker compose cp ../../outputs/unseen-v4/executed-start-checkpoint.pt gpu-agent:/app/model_weights/model-v4.pt
docker compose restart gpu-agent
curl -f http://localhost:19000/stats
```

Check `schema=argus-v4-context-40`, `evaluation_mode=true`, `observations=10000`,
`total_updates=4745`, and model SHA-256
`2dedf7948fb97dc35e8d84101f804a1de5634f4e5fd4766093e4c5da3fe63541`.
The currently running repaired stack already has this model. V1/v2/v3 checkpoints
use incompatible input schemas and must not replace it.

## Open monitoring and send traffic

- Grafana: http://localhost:13000/d/argus-v4-unseen — admin / argus123 on a fresh volume.
- Prometheus targets: http://localhost:19090/targets — seven application targets should be UP.
- The Grafana **Condition** dropdown selects unequal capacities, slowdown, or combined.
- Headline bars show mean completed-case p95/throughput and failure counts;
  time series show actual request activity and injected conditions.

An existing Grafana volume retains its previous password. Monitoring provisioning
is baked into images. After a dashboard edit use `docker compose up --build -d grafana`.

Send an ordinary greedy request (frozen mode keeps learning disabled):

```sh
curl -fsS 'http://localhost:18010/process?policy=argus&learn=false' -H 'Content-Type: application/json' -d '{"request_id":"demo-1","work_ms":100}'
```

Ordinary requests use the `demo` scenario. Use the ARGUS Overview dashboard for
general activity; the v4 condition dashboard is reserved for the controlled suite.

## Replay the controlled comparison

Do not send additional traffic or restart application services during a benchmark.
Verify the evaluated checkpoint first. Preserve existing evidence by selecting a
new output directory:

```sh
python3 scripts/benchmark_v4.py --training-manifest ../../outputs/retraining-v4/training-final.json --plan experiments/v4-unseen.json --output ../../outputs/unseen-v4-rerun
python3 scripts/audit_v4.py --output ../../outputs/unseen-v4-rerun --training ../../outputs/retraining-v4
```

The harness defaults to the repaired ports above; its `--help` lists overrides.
It runs 48 trials / 14,892 requests and may take about half an hour. It drains work,
checks profiles/clocks, freezes learning and restores original profiles when done.
Its output directory must be new. A replay of the published trace is a replication,
not a new unseen test. New traffic and fault schedules must be locked before any
further training or model selection.

Completed-trial Grafana gauges are keyed by scenario/policy/trial, so rerunning
updates them. Exported JSON/CSV remain the permanent evidence. Historical v1/v2/v3
dashboards are archived snapshots, not current v4 measurements.

## Stop and verify

```sh
docker compose logs --tail=100
docker compose down
```

`down` preserves model and monitoring volumes. Do not add `--volumes` unless you
intend to delete them. The regression suite has 23 tests; install all three
requirements files, use a dedicated Redis database and run:

```sh
REDIS_URL=redis://localhost:16379/15 python -m unittest discover -s tests -v
```

See [V4.md](V4.md) for the learning changes, split protocol and measured results.
Prior evidence remains in [BENCHMARK.md](BENCHMARK.md), [RETRAINING.md](RETRAINING.md)
and [CONDITIONS.md](CONDITIONS.md). No changes have been pushed to GitHub.
