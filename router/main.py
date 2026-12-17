import asyncio
import os
import math
import json
import itertools
from collections import deque
import statistics
import common
import time

import httpx
import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import Counter, Gauge, Histogram, CONTENT_TYPE_LATEST, generate_latest

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])
REDIS_URL = os.getenv('REDIS_URL', 'redis://redis:6379')
GPU_AGENT_URL = os.getenv('GPU_AGENT_URL', 'http://gpu-agent:9000')
SERVER_URLS = [f'http://server{i}:8000' for i in range(1, 6)]
POLICIES = {'argus', 'round_robin', 'least_connections','telemetry_heuristic'}
SCENARIOS = {'demo','unequal_capacity','temporary_slowdown','combined','calibration_unequal_capacity','calibration_temporary_slowdown','calibration_combined'}
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10)
routed_total = Counter('router_requests_total', 'Routed requests', ['server_id'])
routing_lat = Histogram('routing_latency_seconds', 'State observation and policy decision', buckets=BUCKETS)
policy_requests = Counter('v2_policy_requests_total', 'Proxy outcomes by policy', ['policy', 'server_id', 'outcome'])
policy_latency = Histogram('v2_policy_request_duration_seconds', 'Router response duration including failures', ['policy'], buckets=BUCKETS)
policy_decision = Histogram('v2_policy_decision_duration_seconds', 'State read and routing decision', ['policy'], buckets=BUCKETS)
policy_active = Gauge('v2_policy_inflight', 'Active proxied requests', ['policy', 'server_id'])
intervention_requests = Counter('v5_policy_interventions_total','ARGUS learned overrides and guarded decisions',['scenario','mode'])
scenario_requests = Counter('v5_scenario_requests_total','Controlled experiment outcomes',['scenario','policy','server_id','outcome'])
scenario_latency = Histogram('v5_scenario_request_duration_seconds','Controlled experiment proxy latency',['scenario','policy'],buckets=BUCKETS)
scenario_active = Gauge('v5_scenario_inflight','Controlled experiment active requests',['scenario','policy','server_id'])
redis_client = None
inflight = [0] * 5
rr_cursor = 0
lc_cursor = 0
aware_cursor = 0
reservation_ids = itertools.count()
reservations = [{} for _ in range(5)]
latest_estimates = [{} for _ in range(5)]
decision_lock = asyncio.Lock()
arrival_history=deque()
training_task = None
training_drops = Counter("dqn_training_dropped_total", "Transitions dropped from bounded training queue")

@app.on_event('startup')
async def startup():
    global redis_client
    redis_client = aioredis.from_url(REDIS_URL, decode_responses=True)
    await redis_client.ping()
    global training_task
    app.state.training_queue = asyncio.Queue(maxsize=4096)
    training_task = asyncio.create_task(training_worker())
    app.state.http = httpx.AsyncClient(timeout=5.0, limits=httpx.Limits(max_connections=256, max_keepalive_connections=64))

@app.on_event('shutdown')
async def shutdown():
    training_task.cancel()
    try:
        await training_task
    except asyncio.CancelledError:
        pass
    await app.state.http.aclose()
    await redis_client.aclose()

async def training_worker():
    while True:
        transition = await app.state.training_queue.get()
        try:
            response = await app.state.http.post(GPU_AGENT_URL+'/train', json=transition, timeout=10.0)
            if response.status_code != 200:
                training_drops.inc()
        except httpx.HTTPError:
            training_drops.inc()
        finally:
            app.state.training_queue.task_done()

async def build_state(work_ms=100):
    values=await redis_client.mget([f'server:{i}:observation' for i in range(1,6)])
    now=time.time();state=[]
    while arrival_history and arrival_history[0][0]<now-2:arrival_history.popleft()
    work=[x[1] for x in arrival_history]
    traffic={"rate":len(work)/2,"mean_work_ms":statistics.mean(work) if work else 0,"std_work_ms":statistics.pstdev(work) if work else 0}
    for i,raw in enumerate(values):
        observation=json.loads(raw) if raw else {'timestamp':now-10,'capacity':1,'pending':100,'nominal_work_ms':100000}
        features,estimated=common.encode_worker(observation,list(reservations[i].values()),work_ms,now,traffic)
        latest_estimates[i]=estimated
        state.extend(features)
    return state

def compute_reward(latency_ms,success):
    return common.reward(latency_ms,success)

def choose_telemetry_heuristic():
    global aware_cursor
    costs=[item['heuristic_cost_ms'] for item in latest_estimates]
    best=min(costs)
    for offset in range(5):
        action=(aware_cursor+offset)%5
        if costs[action]<=best+1e-7:
            aware_cursor=(action+1)%5
            return action

def choose_baseline(policy):
    """No await between choosing a worker and reserving its in-flight slot."""
    global rr_cursor, lc_cursor
    if policy == 'round_robin':
        action = rr_cursor % 5
        rr_cursor += 1
        return action
    minimum = min(inflight)
    # Rotate equal-load ties instead of always favoring the first server.
    for offset in range(5):
        action = (lc_cursor+offset) % 5
        if inflight[action] == minimum:
            lc_cursor = (action+1) % 5
            return action

@app.post('/process')
async def route_request(request: Request, policy: str = 'argus', learn: bool = True, scenario: str = 'demo'):
    global aware_cursor
    if policy not in POLICIES:
        raise HTTPException(422, 'policy must be argus, round_robin, least_connections, or telemetry_heuristic')
    if scenario not in SCENARIOS:
        raise HTTPException(422,'Unknown controlled scenario')
    body = await request.json()
    started = time.monotonic()
    work_ms = body.get('work_ms',50)
    if not isinstance(work_ms,(int,float)) or not math.isfinite(work_ms) or not 0<=work_ms<=2000:
        raise HTTPException(422,'work_ms must be between 0 and 2000')
    arrival_history.append((time.time(),work_ms))
    client = app.state.http
    can_train = policy == 'argus' and learn
    # Serialize state/decision/reservation so concurrent predictions see prior reservations.
    async with decision_lock:
        state = await build_state(work_ms)  # Same observation work for every policy.
        if policy == 'argus':
            try:
                baseline=choose_telemetry_heuristic()
                finish=[item['heuristic_cost_ms'] for item in latest_estimates]
                safe=[i for i,value in enumerate(finish) if value<=finish[baseline]*1.10+25]
                if not learn and len(safe)==1:
                    # With only one permitted action, the ensemble cannot change this decision.
                    prediction={'action':baseline,'evaluation_mode':True,'decision':{'reason':'heuristic_unique',
                      'baseline_action':baseline,'gain_lcb':0,'baseline_finish_ms':finish[baseline],'chosen_finish_ms':finish[baseline]}}
                else:
                    pred = await client.post(f'{GPU_AGENT_URL}/predict',timeout=2.0,json={
                        'state':state,'explore':learn,'baseline_action':baseline})
                    pred.raise_for_status()
                    prediction=pred.json()
                action=int(prediction['action'])
                can_train=can_train and not prediction.get('evaluation_mode',False)
                if action not in range(5):raise ValueError('Invalid agent action')
            except (httpx.HTTPError,ValueError,KeyError):
                policy_latency.labels(policy).observe(time.monotonic()-started)
                policy_requests.labels(policy,'none','decision_error').inc()
                scenario_requests.labels(scenario,policy,'none','decision_error').inc()
                scenario_latency.labels(scenario,policy).observe(time.monotonic()-started)
                return JSONResponse({'error':'agent decision failed'},status_code=503)
        elif policy=='telemetry_heuristic':
            action=choose_telemetry_heuristic()
        else:
            action=choose_baseline(policy)
        # Match simulation: rotate ties after the worker actually selected by ARGUS.
        if policy=='argus':
            aware_cursor=(action+1)%5
            intervention_requests.labels(scenario,prediction.get('decision',{}).get('reason','unknown')).inc()
        token=next(reservation_ids)
        reservations[action][token]={"work_ms":work_ms,"admitted_at":time.time()}
        inflight[action]+=1
        policy_active.labels(policy,str(action+1)).inc()
        scenario_active.labels(scenario,policy,str(action+1)).inc()
    decision_time = time.monotonic()-started
    routing_lat.observe(decision_time)
    policy_decision.labels(policy).observe(decision_time)
    backend_start = time.monotonic()
    outcome = 'error'
    try:
        try:
            resp = await client.post(SERVER_URLS[action]+'/process', json=body, timeout=5.0)
            success = resp.status_code == 200
            outcome = 'success' if success else 'upstream_error'
        except httpx.HTTPError:
            resp = None
            success = False
            outcome = 'timeout_or_connection_error'
        latency_ms = (time.monotonic()-backend_start)*1000
        routed_total.labels(str(action+1)).inc()
        if success:
            result = JSONResponse(resp.json())
        else:
            result = JSONResponse({'error':'upstream failed'},status_code=502)
        if policy=='argus':
            detail=prediction.get('decision',{})
            result.headers['X-ARGUS-Mode']=detail.get('reason','unknown')
            result.headers['X-ARGUS-Baseline']=str(detail.get('baseline_action',-1)+1)
            result.headers['X-ARGUS-Gain']=str(detail.get('gain_lcb',0))
            result.headers['X-ARGUS-Finish']=str(detail.get('chosen_finish_ms',0))
            result.headers['X-ARGUS-Baseline-Finish']=str(detail.get('baseline_finish_ms',0))
        result.headers['X-ARGUS-Policy'] = policy
        result.headers['X-ARGUS-Server'] = str(action+1)
        return result
    finally:
        reservations[action].pop(token,None)
        inflight[action] -= 1
        policy_active.labels(policy,str(action+1)).dec()
        scenario_active.labels(scenario,policy,str(action+1)).dec()
        policy_requests.labels(policy,str(action+1),outcome).inc()
        scenario_requests.labels(scenario,policy,str(action+1),outcome).inc()
        scenario_latency.labels(scenario,policy).observe(time.monotonic()-started)
        policy_latency.labels(policy).observe(time.monotonic()-started)
        if can_train and outcome != 'error':
            transition={'state':state,'action':action,
                        'reward':compute_reward(latency_ms,success),
                        'next_state':await build_state(work_ms)}
            try:
                app.state.training_queue.put_nowait(transition)
            except asyncio.QueueFull:
                training_drops.inc()

@app.post('/benchmark/reset')
async def reset_benchmark():
    global rr_cursor, lc_cursor, aware_cursor
    if any(inflight):
        raise HTTPException(409,'Wait for all requests to drain before resetting')
    rr_cursor = lc_cursor = aware_cursor = 0
    for records in reservations:records.clear()
    arrival_history.clear()
    return {'status':'ok'}

@app.get('/health')
async def health():
    return {'status':'ok','gpu_agent':GPU_AGENT_URL,'inflight':inflight,'training_queue':app.state.training_queue.qsize()}

@app.get('/metrics')
async def metrics():
    return Response(generate_latest(),headers={'Content-Type':CONTENT_TYPE_LATEST})

# Explicit benchmark summaries, distinct from live request counters.
from pydantic import BaseModel, Field
from typing import Literal
benchmark_latency = Gauge('v2_benchmark_client_latency_seconds', 'Completed benchmark client latency quantile', ['policy','trial','quantile'])
benchmark_throughput = Gauge('v2_benchmark_successful_throughput', 'Successful responses per wall-clock second in a completed trial', ['policy','trial'])
benchmark_outcomes = Gauge('v2_benchmark_requests', 'Request outcomes in a completed fixed-trace trial', ['policy','trial','outcome'])

class BenchmarkResult(BaseModel):
    policy: Literal['argus','round_robin','least_connections','telemetry_heuristic']
    trial: int = Field(ge=1,le=20)
    p50_ms: float = Field(ge=0)
    p95_ms: float = Field(ge=0)
    p99_ms: float = Field(ge=0)
    successful_throughput: float = Field(ge=0)
    success: int = Field(ge=0)
    failed: int = Field(ge=0)

@app.post('/benchmark/results')
async def benchmark_results(result: BenchmarkResult):
    for quantile,value in [('0.5',result.p50_ms),('0.95',result.p95_ms),('0.99',result.p99_ms)]:
        benchmark_latency.labels(result.policy,str(result.trial),quantile).set(value/1000)
    benchmark_throughput.labels(result.policy,str(result.trial)).set(result.successful_throughput)
    benchmark_outcomes.labels(result.policy,str(result.trial),'success').set(result.success)
    benchmark_outcomes.labels(result.policy,str(result.trial),'failed').set(result.failed)
    return {'status':'ok'}


scenario_result_latency = Gauge('v5_scenario_benchmark_latency_seconds','Completed scenario trial client latency',['scenario','policy','trial','quantile'])
scenario_result_throughput = Gauge('v5_scenario_benchmark_successful_throughput','Scenario trial successes per elapsed second',['scenario','policy','trial'])
scenario_result_outcomes = Gauge('v5_scenario_benchmark_requests','Scenario trial outcomes',['scenario','policy','trial','outcome'])
scenario_result_workers = Gauge('v5_scenario_benchmark_worker_requests','All scenario trial selections including failures',['scenario','policy','trial','server_id'])

class ScenarioResult(BenchmarkResult):
    scenario: Literal['unequal_capacity','temporary_slowdown','combined','calibration_unequal_capacity','calibration_temporary_slowdown','calibration_combined']
    server_counts: dict[Literal['1','2','3','4','5','unknown'],int] = Field(default_factory=dict)

@app.post('/benchmark/scenario-results')
async def scenario_results(result: ScenarioResult):
    if any(value<0 for value in result.server_counts.values()) or sum(result.server_counts.values())!=result.success+result.failed:
        raise HTTPException(422,'Worker selection totals must match request outcomes')
    labels=(result.scenario,result.policy,str(result.trial))
    for quantile,value in [('0.5',result.p50_ms),('0.95',result.p95_ms),('0.99',result.p99_ms)]:
        scenario_result_latency.labels(*labels,quantile).set(value/1000)
    scenario_result_throughput.labels(*labels).set(result.successful_throughput)
    scenario_result_outcomes.labels(*labels,'success').set(result.success)
    scenario_result_outcomes.labels(*labels,'failed').set(result.failed)
    for worker,count in result.server_counts.items():
        scenario_result_workers.labels(*labels,worker).set(count)
    return {'status':'ok'}
