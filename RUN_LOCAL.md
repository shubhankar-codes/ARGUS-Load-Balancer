# Run ARGUS v5 locally

V5 fixes progress/speed observations and evaluates an explicitly guarded ensemble DQN.
See [V5.md](V5.md) for root-cause evidence and the complete measured outcome.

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

The v5 bundle includes the checkpoint used at the start of the unseen evaluation.
Compose starts in frozen evaluation mode, but a fresh model volume has random
weights until this checkpoint is restored. From the bundled `work/ARGUS-Load-Balancer`:

```sh
docker compose cp ../../outputs/unseen-v5/evaluation-start-checkpoint.pt gpu-agent:/app/model_weights/model-v5.pt
docker compose restart gpu-agent
curl -f http://localhost:19000/stats
```

Check `schema=argus-v5-risk-90`, `evaluation_mode=true`, `observations=30000`,
`total_updates=14745`, `branch_samples=150000`, and model SHA-256
`c87945655157b9e73ee0a405d702fd182c2d04d5f798c3dc1b500caa655e575c`.
The currently running repaired stack already has this model. V1/v2/v3/v4 checkpoints
use incompatible input schemas and must not replace it.

## Open monitoring and send traffic

- Grafana: http://localhost:13000/d/argus-v5-unseen — admin / argus123 on a fresh volume.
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
general activity; the v5 condition dashboard is reserved for the controlled suite.

## Replay the controlled comparison

Do not send additional traffic or restart application services during a benchmark.
Verify the evaluated checkpoint first. Preserve existing evidence by selecting a
new output directory:

```sh
docker compose --profile benchmark build benchmark-v5
docker compose restart router
caffeinate -i docker compose --profile benchmark run --no-deps --name argus-v5-rerun benchmark-v5 --output /results/rerun-001
mkdir -p ../../outputs/unseen-v5-rerun
docker cp argus-v5-rerun:/results/rerun-001/. ../../outputs/unseen-v5-rerun/
python3 scripts/audit_v5.py --output ../../outputs/unseen-v5-rerun --training ../../outputs/retraining-v5
docker rm argus-v5-rerun
```

The dedicated controller uses Docker-bridge service names and the same clock
domain as the workers. Input manifests are baked into its separate image; results
use a Docker-managed volume, avoiding denied workspace bind mounts. It never
loads weights into training or updates the agent. Export results before removing
the stopped controller. Choose a new container name and `/results/...` path for
each replication. Restarting only the router clears prior live counters; the
archived JSON/CSV remain the permanent evidence.
It runs 48 trials / 15,088 requests and may take about half an hour.
The shown macOS `caffeinate -i` prefix prevents idle sleep only for the
benchmark process; omit it on Linux. Bounded clock probes and wall/monotonic pause checks reject
invalid timing; they never bypass the clock guard. Keep the machine awake and
avoid sending other traffic during measurement. It drains work,
checks profiles/clocks, freezes learning and restores original profiles when done.
Its output directory must be new. A replay of the published trace is a replication,
not a new unseen test. New traffic and fault schedules must be locked before any
further training or model selection.

Completed-trial Grafana gauges are keyed by scenario/policy/trial, so rerunning
updates them. Exported JSON/CSV remain the permanent evidence. Historical v1/v2/v3/v4
dashboards are archived snapshots, not current v5 measurements.

## Stop and verify

```sh
docker compose logs --tail=100
docker compose down
```

`down` preserves model and monitoring volumes. Do not add `--volumes` unless you
intend to delete them. The regression suite has 34 tests; install all three
requirements files, use a dedicated Redis database and run:

```sh
REDIS_URL=redis://localhost:16379/15 python -m unittest discover -s tests -v
```

See [V5.md](V5.md) for the learning changes, split protocol and measured results.
Prior evidence remains in [BENCHMARK.md](BENCHMARK.md), [RETRAINING.md](RETRAINING.md)
and [CONDITIONS.md](CONDITIONS.md). Two host-controller attempts stopped at strict clock checks (930xxx then 940xxx)
and are retained separately under `outputs/unseen-v5-initial-clock` and
`outputs/unseen-v5-host-clock`. The published complete run uses 950xxx seeds,
generated after the policy was frozen, with no model/gate changes. The final
controller is inside Docker. Its plan is `v5-unseen-container.json`; the model's
training and validation never read that file.
