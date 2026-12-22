# ARGUS v7 | Examination portal

Run from this directory with Docker Desktop running. The application and monitoring ports bind to loopback. The application uses 100 synthetic records in PostgreSQL. The public demo access code is 2026.

- [Exam portal via ARGUS](http://localhost:18700) and [via NGINX](http://localhost:18701)
- [Replay controls](http://localhost:18702) and [live Grafana](http://localhost:13700/d/argus7?from=now-5m&to=now&refresh=5s)
- [Prometheus](http://localhost:19790/targets) and [pool health](http://localhost:18700/health)

## Demonstration

Open Grafana, then the portal. Try CS0001 and CS0013, and print a marksheet. Open replay controls and start one four-trial comparison. Leave both portals idle during measurement. Watch worker CPU and queues rise and the server count move from two toward five, then fall as the traffic recedes. After all four trials, compare successful responses within one second, p95 and failures. Grafana refreshes every five seconds. The headline values persist after the live window moves on.

## Method

A lookup checks a PBKDF2 access code, runs a PostgreSQL join and returns six subject scores. Every benchmark response is checked against database records. Each policy receives two 21-second arrival schedules, with a 12-second 135 requests/s spike between periods at 12 requests/s. The load generator starts requests on schedule independently of prior responses. Latency includes dispatch lag and failed attempts. Client timeout is six seconds and upstream read timeout is five seconds. The first pair starts with ARGUS and the second starts with NGINX. Each trial starts with two idle workers. Pool histories and response details are retained under /runs in the bench volume.

NGINX uses least connections. Its upstream membership follows the same healthy pool via graceful reloads. Both routes have the same CPU and queue controller. It checks the portal and database approximately twice per second, scales out at 68% average process CPU or three queued requests, adds two slots if six requests queue, and scales in after ten low-load samples. It drains before stopping. Five small supervisor containers are reserved. Actual portal processes start and stop inside them. A stopped application restarts through the health loop. A standby process can substitute for a missing slot.

ARGUS chooses the earliest projected finish using measured service time, current queues and in-flight requests. Once all five workers are ready and traffic reaches 10 requests/s, the frozen v6 Double DQN can override this choice within its 25 ms prediction guard. A lookup's cost is estimated from recent service time. The checkpoint was trained on simulation. The agent performs routing only. Scaling is rule-based. A shared policy isolates the routing comparison. A single-machine replay with two cases gives descriptive results, with limited generalizability.

## Start and reproduce

From the v7 folder run `./start.sh`. The agent image includes the trained v6 model from `argus-v6.pt` and runs on CPU. The script pulls PostgreSQL and builds the portal services. Allow about 15 seconds for database initialization. To stop, use `docker compose down`. The application data and replay records use named Docker volumes.

Run `python3 verify_web.py` when idle to check both portal routes. Use `docker compose exec -T bench python check.py` when idle to deliberately stop worker 2 and check recovery. The supervisor remains available to start a replacement application. Use `docker compose logs -f bench` for progress. The controls page prevents overlapping replays. Export the finished run from this directory:

```sh
run_id=$(curl -fsS http://localhost:18702/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["run"])')
docker compose cp "bench:/runs/$run_id" "$run_id"
python3 audit.py "$run_id" --live
```

For the bundled report run `python3 audit.py ../../../outputs/argus-v7/final` without the live flag. The dashboard shows the most recent run. The initial stress test and its original gateway are in outputs/argus-v7 for comparison. In the revised router, when another decision is waiting for inference, the new request uses telemetry immediately. The default v5 stack uses separate ports.

## Measure the Double DQN contribution

Open [the Double DQN dashboard](http://localhost:13700/d/argus7dqn?from=now-15m&to=now&refresh=5s) and choose **Compare all three** under [replay controls](http://localhost:18702/). Leave the portal idle until 18 trials finish. The original four-trial demo has separate headline metrics. Both dashboards share live worker graphs.

- **ARGUS** uses the frozen, guarded Double DQN when eligible.
- **Telemetry** sends the same requests to the same gateway with `telemetry_only=true`. It skips the prediction call while retaining telemetry, reservations, tie breaking and autoscaling.
- **NGINX** uses least connections on the shared pool.

Each of six schedules (seeds 73001–73006) runs once per route. All six route orders occur once. Each route receives 10,368 lookups. The dashboard reports pooled latency from scheduled arrival, including dispatch lag. A positive saving is 100 × (telemetry latency − ARGUS latency) / telemetry latency. Only compare after all 18 trials. A learned override counts a returned decision that changed the telemetry choice. Enabling inference also adds overhead when predictions agree with telemetry.

Export and audit as above, then run `python3 paired.py "$run_id"` to generate the matched table. Each schedule is one observation for the paired analysis. Pooled p95 and the average of six trial p95s answer different questions. The experiment measures the total effect of enabling the guarded Double DQN on this machine. It cannot identify the causal effect of an individual override.

### Recorded comparison

[View the Double DQN report (PDF)](reports/double-dqn.pdf) · [Download the 18 trial measurements (CSV)](reports/trials.csv)

![ARGUS with and without Double DQN and NGINX](reports/double-dqn.png)

The largest two latency improvements occurred on schedules with zero learned overrides. The differences include inference timing and host variation. All 810 NGINX failures occurred in one trial with high dispatch lag. As a follow-up check, schedules 1, 2, 3 and 6 met a 10 ms mean dispatch lag limit on every route. Across those schedules, NGINX had the lowest mean latency and ARGUS with Double DQN had the lowest p95.
