# Reproduce the policy comparison

The comparison uses the same `/process` implementation, backend pool, Redis state
read, shared HTTP connection pool and 5-second upstream timeout for every policy.

- `policy=round_robin`: rotate through all five backends.
- `policy=least_connections`: choose the backend with the fewest outstanding
  proxied requests, including requests queued at a backend. Rotate equal-load ties.
  This is an application-level approximation of Least-Connections; it does not
  count idle pooled TCP sockets.
- `policy=argus&learn=false`: greedy DQN inference with exploration disabled.
  The benchmark also freezes training globally and verifies the model hash and
  update count before/after measurement. No fallback policy substitutes for DQN.

All five workers have identical capacity: two concurrent tasks each. Their service
workload is a controlled asynchronous delay, not a CPU-intensive application.

Each replay has 350 identical, timestamped requests: 10 seconds at 4 requests/s
with 100ms service time; 15 seconds at 18 requests/s with 600ms service time;
then 10 seconds at 4 requests/s with 100ms service time. This shortens the earlier
live-demo phases while preserving its steady/spike/recovery traffic pattern.
A SHA-256 digest identifies the complete shared trace.

Each policy runs three times. Orders rotate RR/LC/ARGUS, LC/ARGUS/RR,
ARGUS/RR/LC. All backend work must drain; worker telemetry and baseline cursors
reset before each trial. The model weights remain unchanged throughout.

```sh
python3 scripts/benchmark.py --output ../../outputs/comparison
```

Defaults match this Mac's alternate ports. Use `--help` for endpoint overrides.
Stop unrelated load generators before running. Do not send manual requests during
measurement. The older ARGUS stack on other ports is not a benchmark target.

The script restores the previous agent evaluation setting when it finishes.

Artifacts:

- `benchmark-results.json`: trace, model hash, timings, nine run summaries and
  aggregate results with trial ranges.
- `benchmark-requests.csv`: one row per offered request, including errors, HTTP
  status, server ID, phase, launch lag and latency.

Latency starts at the scheduled request arrival and ends at the response or error,
so client-side dispatch lag is visible. CSV `wire_latency_ms` excludes dispatch lag.
All-outcome p95/p99 include failures; successful-response p95 is reported separately.
Successful throughput is successes divided by the greater of the nominal 35-second
trial length and the last response time, including the drain of in-flight responses.
Aggregate quantiles pool request rows; aggregate throughput uses total successes
and the sum of trial durations. Grafana top panels show *mean trial p95* and
*mean trial throughput*, which are labeled separately from pooled statistics.

Open http://localhost:13000/d/argus-comparison for completed-trial summaries and
live per-policy rate/latency plots. API credentials are the existing demo credentials.
Raw metrics at `/metrics` use `policy_*` for live proxy measurements and
`benchmark_*` for completed-trial summaries. Prometheus counters are never reset
between trials.

Interpretation: this experiment measures the current checkpoint and implementation
on one local, homogeneous synthetic workload. Report failures alongside latency.
Three repetitions provide a range, not proof of statistical significance or general
superiority. A DQN model can perform worse than these simple baselines.

## Measured result — 11 December 2026

Nine runs replayed the same 350-request trace, giving 1,050 offered requests per
policy. The frozen checkpoint had 2,000 training updates. All 3,150 request rows
were audited against the shared trace; weights and update count stayed unchanged.

- round_robin: 1050/1050 successful; 0.00% failures; pooled client p95 1811.03 ms; successful throughput 10.000 requests/s.
- least_connections: 1050/1050 successful; 0.00% failures; pooled client p95 1808.59 ms; successful throughput 10.000 requests/s.
- argus: 174/1050 successful; 83.43% failures; pooled client p95 5031.48 ms; successful throughput 1.458 requests/s.

P95 includes failed attempts. Successful-response p95 is also available in JSON.
The current ARGUS checkpoint routed all 1,050 requests to worker 3 (confirmed by
router metrics). Both baselines distributed 210 requests to each of five workers.
This local evaluation shows policy collapse in this checkpoint, not a DQN win.
The baseline latency ranges overlap closely; the small difference does not establish
that Least-Connections is generally better than Round-Robin.

## Reuse the evaluated checkpoint

The comparison bundle includes `comparison/frozen-model.pt`, the exact checkpoint
used in these runs. Copy it to the agent's model volume and restart the agent
before reproducing the experiment on another machine. From this workspace:

```sh
docker compose cp ../../outputs/comparison/frozen-model.pt gpu-agent:/app/model_weights/model.pt
docker compose restart gpu-agent
python3 scripts/benchmark.py --output ../../outputs/comparison-rerun
```

Adjust file paths to match an extracted download. Results JSON records both the
model tensor fingerprint and the exported checkpoint file checksum. The CSV and
router counters agree on 1,050 requests per policy, 3,150 in total.
