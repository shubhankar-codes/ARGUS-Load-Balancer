# ARGUS v2 retraining and unchanged HTTP evaluation

The original comparison and v1 model remain in `outputs/comparison` in this
workspace. V2 uses a separate checkpoint, `/app/model_weights/model-v2.pt`.

## Learning changes

- Double DQN: the online network selects the next action; the target network
  evaluates it. Discount 0.9, target synchronization every 200 optimizer steps.
- Uniform experience replay: capacity 50,000, warmup 512, batch size 128,
  one optimizer step per two observed transitions. Adam learning rate 0.0005,
  Huber loss and gradient norm limit 5.
- Exploration decreases linearly from 1 to 0.05 over 40,000 observations.
  Evaluation disables exploration and training globally.
- A shared two-layer 64-unit MLP scores every worker using its five features
  and the mean worker features. There is no server-index input, hard-coded
  least-load score, fallback policy or action mask. Exact Q-value ties use
  seeded uniform selection. Reordering workers reorders their Q-values.
- Checkpoints include online/target weights, optimizer state, replay,
  exploration state, observation/update counters and training provenance.

Each worker has five input features: CPU / 100, current router outstanding
requests / 10 (capped at 100 outstanding requests), last service time / 1000,
backend error ratio, and incoming work_ms / 2000. The 25-input schema differs
from v1. Outstanding requests include backend queueing and are reserved while
holding the same decision lock for all policies, so overlapping predictions do
not observe an already outdated reservation count. Service time excludes queue
wait. All three policies perform the same state collection.

The reward is `1 - log1p(latency_ms / 250) - (0 if success else 2)`.
It has no latency plateau: slow successful responses remain distinguishable,
and a timeout gets a separate failure penalty. The old reward saturated for
all sufficiently slow responses. The training simulator and router use the
same reward formula.

Completed HTTP experiences are placed in a bounded background training queue
(capacity 4096). Full queues or failed training calls increment a drop counter.
Training availability does not discard a completed backend response.

## Training protocol

First train a fresh model on 60,000 transitions from randomized FCFS queueing
simulations with five identical two-slot workers. Training seed: 1907; episodes
use successive seeds. Rates and service delays vary in random blocks; arrival
intervals are exponential and service sizes lognormal. These are not the fixed
HTTP benchmark trace. Candidate checkpoints are evaluated every 10,000
transitions on independent simulation validation seeds 71001–71003; the highest
mean validation reward selects the checkpoint. All candidates are recorded.

Then fine-tune using 1,800 real HTTP requests generated with seed 3007, randomized
rates, service sizes and arrival gaps. The agent must receive every completed
transition before freezing. The live-training trace and request results are saved.
The evaluated checkpoint is the result after this predeclared live-training budget.

```sh
docker compose build gpu-agent
docker compose run --rm --no-deps gpu-agent python train_offline.py --transitions 60000
docker compose up --build -d
docker compose restart gpu-agent
# Wait until http://localhost:19000/stats responds before fine-tuning.
python3 scripts/finetune_live.py --output ../../outputs/retraining-v2
python3 scripts/benchmark.py --output ../../outputs/comparison-v2
```

This is simulation pretraining plus real HTTP fine-tuning; do not describe it as
training exclusively on production traffic. CPU/BLAS thread counts are capped at
one for this small model to avoid oversubscription.

## Evaluation remains fixed

The HTTP trace has SHA-256
`b650a5bee5e489cafbd4e0e099c0e87ab8870e9282a4dfb81f9af66beed44aad`.
It has 350 requests: 10 seconds at 4 requests/s and 100ms work; 15 seconds at
18 requests/s and 600ms work; 10 seconds at 4 requests/s and 100ms work.
Three trials per policy rotate the same RR/LC/ARGUS order. Backends drain and
reset between runs. Both baselines, all worker capacities, proxy timeouts,
request bodies, trace timing and latency/throughput accounting are unchanged.
The agent's tensor hash and update count must be constant throughout evaluation.

V2 changes the shared router observation/decision handling, so baselines are rerun
on that same new router. Do not compare old versus new numbers as if no software
changed. The contemporaneous v2 comparison determines whether the new DQN beats
the baselines. Improvement over v1 alone does not establish superiority.

## Measured result — 12 December 2026

The exact original trace and benchmark script were retained. All nine runs and
3,150 request rows passed audit. Weights, 11,800 observations and 5,645 optimizer
updates stayed constant during evaluation. Router outcome counters agree with
the saved CSV. The trained model is pinned in evaluation mode for repeatable demos.

- round_robin: 1050/1050 successes; 0 failures; pooled p95 1859.99 ms; pooled p99 2093.15 ms; successful throughput 10.00 requests/s; trial p95 range 1809.12–2003.34 ms.
- least_connections: 1050/1050 successes; 0 failures; pooled p95 1809.04 ms; pooled p99 1866.40 ms; successful throughput 10.00 requests/s; trial p95 range 1804.21–1807.14 ms.
- argus: 1050/1050 successes; 0 failures; pooled p95 1934.70 ms; pooled p99 2214.85 ms; successful throughput 10.00 requests/s; trial p95 range 1806.47–2105.92 ms.

Compared with v1, ARGUS failures fell from 876/1050 to
0/1050. Its pooled p95 fell from 5031.48 ms
to 1934.70 ms. It used all five workers: {'5': 195, '2': 204, '4': 219, '1': 221, '3': 211}.

V2 does not beat the contemporaneous baselines: Least-Connections has lower mean,
p95 and p99 latency; Round-Robin also has lower pooled p95 and p99. This is a
reliability improvement over the failed v1 checkpoint, not a demonstrated latency
advantage over traditional algorithms. All policies complete the offered trace
at 10 successful responses per second on average; that is not a maximum-capacity
throughput measurement.

One Round-Robin trial had a 121.95ms maximum generator dispatch lag; the other
policy runs had maximum lags below 8ms. The CSV includes wire latency and dispatch
lag separately. Retain the run and its variability rather than discarding it.
Three trials on one local homogeneous delay workload do not establish general
performance or statistical significance.

The successful offline search explored 60,000 transitions and selected the model
at 10,000 observations (4,745 optimizer updates). Live fine-tuning retained 1,800
more observations (1,798 successes, two failures during exploration), ending at
11,800 observations and 5,645 optimizer updates. There were no missing HTTP
training transitions. The selected model was never fitted to the HTTP evaluation
trace. Training-provenance.json links the checkpoint, seeds and recorder checksum.

The before/after improvement reflects architecture, reward, observations, training
and runtime changes together; it is not an isolated test of the reward formula.

For this Mac, the v2 dashboard is http://localhost:13000/d/argus-v2-comparison.
Its top panels show mean trial p95 (ARGUS 1.91s, RR 1.87s, LC 1.81s), whereas
pooled request p95 values above are ARGUS 1.93s, RR 1.86s, LC 1.81s. Both
aggregations are labeled and saved. The original dashboard is an archived v1
snapshot so it cannot silently display new v2 measurements.

## Restore the evaluated model for a repeatable demo

Compose starts the agent in evaluation mode, including after container restarts.
The live fine-tuning script explicitly enables training and freezes the model
afterward. Do not demonstrate a fresh randomly initialized model as the evaluated
checkpoint. In a downloaded bundle, restore `comparison-v2/frozen-model.pt`:

```sh
docker compose up --build -d
docker compose cp /absolute/path/to/comparison-v2/frozen-model.pt gpu-agent:/app/model_weights/model-v2.pt
docker compose restart gpu-agent
```

The expected evaluated tensor fingerprint is
`f6b80d83798ff602c951b73d6fa3a9952d38035ca87ea9f0cfa1a1f258415019`.
Check `/stats` for that fingerprint, 11,800 observations, 5,645 optimizer updates
and evaluation_mode=true before showing the demo. Restore changes neither the
original model nor the saved v1 measurements.
