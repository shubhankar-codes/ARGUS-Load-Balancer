"""HTTP demo worker with bounded concurrency and live Redis telemetry."""
import asyncio
import itertools
import json
import os
import time
from typing import Literal
from contextlib import asynccontextmanager, suppress

import psutil
import redis.asyncio as redis
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, model_validator
from prometheus_client import Counter, Gauge, Histogram, CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

SERVER_ID = os.getenv('SERVER_ID', '1')
process_info = psutil.Process()
process_info.cpu_percent()
requests = Counter('backend_requests_total', 'Completed requests', ['server_id', 'status'])
latencies = Histogram('request_latency_seconds', 'Worker latency including queue time', ['server_id'])
cpu_gauge = Gauge('cpu_usage_percent', 'Worker process CPU percent (capped at 100)', ['server_id'])
queue_gauge = Gauge('queue_length', 'Requests waiting for a worker', ['server_id'])
capacity_gauge = Gauge('worker_capacity','Concurrent service slots',['server_id'])
slowdown_gauge = Gauge('worker_slowdown_factor','Current wall-clock service multiplier',['server_id'])
suite_capacity = Gauge('v3_suite_worker_capacity','Last observed capacity within a controlled condition',['scenario','server_id'])
suite_factor = Gauge('v3_suite_worker_slowdown_factor','Last observed slowdown factor within a controlled condition',['scenario','server_id'])
slowed_counter = Counter('worker_slowed_jobs_total','Jobs starting during a slowdown',['server_id'])
profile={'scenario':'demo','workers':int(os.getenv('WORKERS','2')),'base_multiplier':1.0,'epoch':0.0,'slowdowns':[]}
started_jobs=0
slowed_jobs=0
job_ids=itertools.count()
queued_jobs={}
active_jobs={}
service_ratio=1.0
service_fast=service_slow=1.0
service_variance=0.0
ratio_sample_at=time.time()
last_observation={}

def service_factor(now=None):
    now=time.time() if now is None else now
    elapsed=now-profile['epoch']
    factor=profile['base_multiplier']
    for window in profile['slowdowns']:
        if window['start_s']<=elapsed<window['end_s']:
            factor*=window['multiplier']
    return factor

waiting = 0
active = 0
completed = 0
failed = 0
last_latency = 0.0
last_service = 100.0
slots = asyncio.Semaphore(int(os.getenv('WORKERS', '2')))

async def publish():
    global last_observation
    cpu = min(100.0, process_info.cpu_percent())
    capacity_gauge.labels(SERVER_ID).set(profile["workers"])
    slowdown_gauge.labels(SERVER_ID).set(service_factor())
    suite_capacity.labels(profile["scenario"],SERVER_ID).set(profile["workers"])
    suite_factor.labels(profile["scenario"],SERVER_ID).set(service_factor())
    cpu_gauge.labels(SERVER_ID).set(cpu)
    queue_gauge.labels(SERVER_ID).set(waiting)
    wall=time.time()
    tick=time.monotonic()
    overdue=max([1.0]+[(tick-job['start'])*1000/max(job['work_ms'],20) for job in active_jobs.values()])
    observation={'capacity':profile['workers'],'pending':len(queued_jobs)+len(active_jobs),
                 'nominal_work_ms':sum(job['work_ms'] for job in queued_jobs.values())+sum(job['work_ms'] for job in active_jobs.values()),
                 'oldest_wait_ms':max([0.0]+[(tick-job['entered'])*1000 for job in queued_jobs.values()]),
                 'active':[{'work_ms':j['work_ms'],'elapsed_ms':max(0,(tick-j['start'])*1000)} for j in active_jobs.values()],
                 'queued_work_ms':[j['work_ms'] for j in queued_jobs.values()],
                 'service_fast':service_fast,'service_slow':service_slow,'service_variance':service_variance,
                 'service_ratio':service_ratio,'sample_age_s':max(0,wall-ratio_sample_at),
                 'overdue_ratio':min(8,overdue),'timestamp':wall,'errors':failed/max(1,completed)}
    last_observation=observation
    async with app.state.redis.pipeline(transaction=True) as pipe:
        pipe.set(f'server:{SERVER_ID}:observation',json.dumps(observation),ex=5)
        for key, value in {'cpu': cpu, 'queue': waiting, 'latency': last_latency, 'service': last_service,
                           'errors': failed / max(1, completed)}.items():
            pipe.set(f'server:{SERVER_ID}:{key}', value, ex=5)
        await pipe.execute()

async def telemetry():
    while True:
        try:
            await publish()
        except redis.RedisError:
            pass  # Retry; existing keys expire rather than silently becoming stale.
        await asyncio.sleep(0.1)

@asynccontextmanager
async def lifespan(app):
    app.state.redis = redis.from_url(os.getenv('REDIS_URL', 'redis://redis:6379'))
    await app.state.redis.ping()
    await publish()
    task = asyncio.create_task(telemetry())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    await app.state.redis.aclose()

app = FastAPI(lifespan=lifespan)

class Job(BaseModel):
    request_id: str | None = None
    work_ms: int = Field(default=50, ge=0, le=2000)

@app.post('/process')
async def process(job: Job):
    global waiting, completed, last_latency, last_service, active, started_jobs, slowed_jobs, service_ratio, ratio_sample_at, service_fast, service_slow, service_variance
    started = time.monotonic()
    token=next(job_ids)
    queued_jobs[token]={"work_ms":job.work_ms,"entered":started}
    waiting += 1
    acquired = False
    try:
        await slots.acquire()
        acquired = True
        active += 1
        active_jobs[token]={"work_ms":job.work_ms,"start":time.monotonic()}
    finally:
        waiting -= 1
        queued_jobs.pop(token,None)
    try:
        # Controlled async service delay for queueing experiments, not a CPU benchmark.
        service_started_wall = time.time()
        factor = service_factor(service_started_wall)
        started_jobs += 1
        if factor > 1.0:
            slowed_jobs += 1
            slowed_counter.labels(SERVER_ID).inc()
        service_start = time.monotonic()
        await asyncio.sleep(job.work_ms * factor / 1000)
        last_service = (time.monotonic()-service_start)*1000
        if job.work_ms>0:
            sample=max(.25,min(8,last_service/job.work_ms))
            service_variance=.9*service_variance+.1*(sample-service_ratio)**2
            service_fast=.5*service_fast+.5*sample
            service_slow=.95*service_slow+.05*sample
            service_ratio=.8*service_ratio+.2*sample
            ratio_sample_at=time.time()
        last_latency = (time.monotonic() - started) * 1000
        completed += 1
        requests.labels(SERVER_ID, 'success').inc()
        latencies.labels(SERVER_ID).observe(last_latency / 1000)
        return {'status': 'ok', 'server': SERVER_ID, 'request_id': job.request_id,
                'latency_ms': round(last_latency, 3), 'service_ms': round(last_service, 3),
                'service_factor':factor,'worker_capacity':profile['workers'],
                'service_started_s':service_started_wall-profile['epoch'],
                'scenario':profile['scenario']}
    finally:
        active_jobs.pop(token,None)
        if acquired:
            active -= 1
            slots.release()

@app.get('/health')
async def health():
    await app.state.redis.ping()
    return {'status': 'ok', 'server': SERVER_ID, 'waiting': waiting, 'active':active, 'profile':profile, 'current_factor':service_factor(),
            'started_jobs':started_jobs,'slowed_jobs':slowed_jobs,'server_now':time.time(), 'observation':last_observation}

@app.get('/metrics')
async def metrics():
    return Response(generate_latest(), headers={'Content-Type': CONTENT_TYPE_LATEST})


@app.post('/benchmark/reset')
async def benchmark_reset():
    global last_latency, last_service, completed, failed, service_ratio, ratio_sample_at, service_fast, service_slow, service_variance
    if waiting or active:
        raise HTTPException(409, 'Worker is still busy')
    last_latency = 0.0
    last_service = 100.0
    service_ratio=1.0
    service_fast=service_slow=1.0
    service_variance=0.0
    ratio_sample_at=time.time()
    completed = failed = 0
    await publish()
    return {'status':'ok'}


class Slowdown(BaseModel):
    start_s: float = Field(ge=0,allow_inf_nan=False)
    end_s: float = Field(gt=0,allow_inf_nan=False)
    multiplier: float = Field(ge=1,le=8,allow_inf_nan=False)

    @model_validator(mode='after')
    def ordered_interval(self):
        if self.end_s<=self.start_s:
            raise ValueError('end_s must be after start_s')
        return self

class BenchmarkProfile(BaseModel):
    scenario: Literal['demo','unequal_capacity','temporary_slowdown','combined','calibration_unequal_capacity','calibration_temporary_slowdown','calibration_combined'] = 'demo'
    workers: int = Field(ge=1,le=16)
    base_multiplier: float = Field(default=1,ge=.25,le=8,allow_inf_nan=False)
    epoch: float = Field(default=0,ge=0,allow_inf_nan=False)
    slowdowns: list[Slowdown] = Field(default_factory=list,max_length=1)

@app.post('/benchmark/profile')
async def configure_profile(req: BenchmarkProfile):
    global profile,slots,last_service,last_latency,completed,failed,started_jobs,slowed_jobs,service_ratio,ratio_sample_at,service_fast,service_slow,service_variance
    if waiting or active:
        raise HTTPException(409,'Drain the worker before changing capacity or fault schedule')
    profile=req.model_dump()
    slots=asyncio.Semaphore(req.workers)
    last_service=100.0
    service_ratio=1.0
    service_fast=service_slow=1.0
    service_variance=0.0
    ratio_sample_at=time.time()
    queued_jobs.clear()
    active_jobs.clear()
    last_latency=0.0
    completed=failed=started_jobs=slowed_jobs=0
    await publish()
    return {'status':'ok','server':SERVER_ID,'profile':profile,'server_now':time.time(), 'observation':last_observation}
