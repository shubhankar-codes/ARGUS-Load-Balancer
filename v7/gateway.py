"""Shared capacity controller, readiness probes and guarded ARGUS routing."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import statistics
import time

import aiohttp
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from prometheus_client import Gauge, Counter, generate_latest, CONTENT_TYPE_LATEST

import common
import database
from worker import Lookup

workers = range(1, 6)
pool = Path("/pool/backends")
ready = {}
reservations = {i: {} for i in workers}
arrivals = deque()
cursor = 1
inference = asyncio.Lock()
desired = 2
agent_ok = False
expected = "ab0e95ee62f95a24dcfdd467b9903c6c5dc16a40745a3acc2b66bcc60b950a13"
metrics = {name: Gauge("exam_"+name, "Portal "+name, ["worker"])
           for name in ["ready","cpu","rss","queued","service_ms","running"]}
target = Gauge("exam_target", "Desired portal processes")
decisions = Counter("exam_decisions", "ARGUS decisions", ["mode"])
agent_health = Gauge("exam_agent_ready", "Verified frozen agent")
scale = Counter("exam_scaling", "Changes to desired replicas", ["direction"])


def set_pool(ids):
    config = "".join(f"server w{i}:8000 max_fails=0;\n" for i in sorted(ids))
    config = config or "server 127.0.0.1:1 down;\n"
    if not pool.exists() or pool.read_text() != config:
        temp = pool.with_suffix(".tmp")
        temp.write_text(config)
        temp.replace(pool)


async def observe(i):
    try:
        response = await app.state.client.get(f"http://w{i}:8100/health", timeout=.8)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        return {"ready": False, "running": False}


async def power(i, enabled):
    try:
        request = await app.state.client.post(f"http://w{i}:8100/power/{int(enabled)}")
        request.raise_for_status()
    except httpx.HTTPError:
        logging.exception("Supervisor unavailable w%s", i)


async def manage():
    global ready, desired, agent_ok
    quiet = 0
    retiring = {}
    previous = set()
    misses = {i:0 for i in workers}
    while True:
        try:
            checks = dict(zip(workers, await asyncio.gather(*(observe(i) for i in workers))))
            online = {i: h for i,h in checks.items() if h['ready'] and i <= desired}
            queue = sum(h['queued'] for h in online.values())
            cpu = statistics.mean(h['cpu'] for h in online.values()) if online else 0
            old = desired
            if queue >= 3 or cpu >= 68:
                desired = min(5, desired + (2 if queue >= 6 else 1))
                quiet = 0
            elif len(online) == desired and cpu < 25 and queue == 0:
                quiet += 1
                if quiet >= 10:
                    desired = max(2, desired - 1)
                    quiet = 0
            else:
                quiet = 0
            if old != desired:
                scale.labels("up" if desired > old else "down").inc()
            # If a whole slot goes offline, start a spare until the base pool returns.
            for i,h in checks.items():
                misses[i] = 0 if h['ready'] or i > desired else misses[i]+1
            missing = sum(n >= 4 for n in misses.values())
            wanted = set(range(1, min(5, desired + missing) + 1))
            ready = {i:h for i,h in checks.items() if h['ready'] and i in wanted}
            if set(ready) != previous or not pool.exists():
                set_pool(ready)
                previous = set(ready)
            target.set(desired)
            tasks = []
            for i,h in checks.items():
                for name,value in dict(ready=i in ready, running=h['running'], cpu=h.get('cpu',0),
                                       rss=h.get('rss',0), queued=h.get('queued',0),
                                       service_ms=h.get('service',0)).items():
                    metrics[name].labels(str(i)).set(float(value))
                if i in wanted:
                    retiring.pop(i, None)
                    if not h['running']:
                        tasks.append(power(i,True))
                elif h['running']:
                    since = retiring.setdefault(i,time.monotonic())
                    if time.monotonic()-since > 1 and not h.get('queued') and not h.get('elapsed_ms'):
                        tasks.append(power(i,False))
            await asyncio.gather(*tasks)
            try:
                stats = (await app.state.client.get("http://agent:9000/stats",timeout=.5)).json()
                agent_ok = stats.get("evaluation_mode") and stats.get("model_sha256")==expected
            except (ValueError,httpx.HTTPError):
                agent_ok = False
            agent_health.set(float(bool(agent_ok)))
        except Exception:
            logging.exception("Controller tick failed")
        await asyncio.sleep(.5)


@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(database.seed)
    set_pool([])
    async with (httpx.AsyncClient(timeout=5) as app.state.client,
                aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=800),
                                      timeout=aiohttp.ClientTimeout(total=5)) as app.state.upstream):
        task = asyncio.create_task(manage())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


app = FastAPI(lifespan=lifespan)


@app.get("/metrics")
async def prometheus():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
async def health():
    return dict(ready=sorted(ready), desired=desired, agent=agent_ok, workers=ready)


@app.get("/")
async def home():
    return FileResponse("index.html")


async def choose(use_dqn=True):
    global cursor
    now = time.time()
    arrivals.append(now)
    while arrivals[0] < now - 2:
        arrivals.popleft()
    if not ready:
        raise HTTPException(503,"No healthy portal workers")
    # The real work size is unknown. Estimate a lookup from measured service times.
    nominal = statistics.median(h['service'] for h in ready.values())
    traffic = dict(rate=len(arrivals)/2, mean_work_ms=nominal, std_work_ms=0)
    state = []
    finish = {}
    for i,h in sorted(ready.items()):
        speed = h['service']/nominal
        busy = h['elapsed_ms'] > 0
        active = [dict(work_ms=nominal,elapsed_ms=h['elapsed_ms'])] if busy else []
        sample = dict(capacity=1, timestamp=h['timestamp'], active=active, service_ratio=speed,
                      queued_work_ms=[nominal]*h['queued'], oldest_wait_ms=h['oldest_ms'])
        local = list(reservations[i].values())
        # In this dedicated ARGUS path, locally tracked work covers the full
        # request. Cap a stale queue report after responses have drained.
        sample['queued_work_ms'] = [nominal] * max(0,len(local)-int(busy))
        sample['timestamp'] = now
        features,estimate = common.encode_worker(sample,local,nominal,now,traffic)
        state.extend(features)
        finish[i] = estimate['heuristic_cost_ms']
    baseline = min(finish,key=lambda i:(finish[i], (i-cursor)%5))
    choice, mode = baseline, "telemetry"
    # The v6 checkpoint requires exactly five valid worker observations.
    # Never queue requests behind inference. While one prediction is in
    # flight, concurrent arrivals use live telemetry and reserve immediately.
    candidates = sum(t <= finish[baseline]+25 for t in finish.values())
    if (use_dqn and len(finish)==5 and agent_ok and len(arrivals)>=20
            and candidates>1 and not inference.locked()):
        try:
            async with inference:
                response = await app.state.client.post("http://agent:9000/predict",timeout=.04,
                    json=dict(state=state,explore=False,baseline_action=baseline-1))
            response.raise_for_status()
            prediction = response.json()
            selected = prediction['action']+1
            if selected in ready and prediction['evaluation_mode']:
                choice, mode = selected, prediction['decision']['reason']
        except (httpx.HTTPError,ValueError,KeyError):
            mode = "fallback"
    if choice not in ready:
        if not ready:
            raise HTTPException(503,"No healthy portal workers")
        choice, mode = min(ready,key=lambda i:len(reservations[i])), "fallback"
    cursor = choice%5+1
    decisions.labels(mode).inc()
    return choice,mode,nominal


@app.post("/result")
async def result(lookup: Lookup, telemetry_only: bool = False):
    token = object()
    i,mode,nominal = await choose(not telemetry_only)
    reservations[i][token] = dict(admitted_at=time.time(),work_ms=nominal)
    try:
        async with app.state.upstream.post(f"http://w{i}:8000/result",json=lookup.model_dump()) as r:
            return Response(await r.read(),status_code=r.status,media_type="application/json",
                            headers={"X-Argus-Mode":mode})
    except (aiohttp.ClientError,asyncio.TimeoutError):
        raise HTTPException(503,"Worker unavailable")
    finally:
        reservations[i].pop(token,None)
