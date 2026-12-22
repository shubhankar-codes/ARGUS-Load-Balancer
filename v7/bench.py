"""Scheduled, open-loop HTTP clients. Only the two local portal targets are allowed."""
import asyncio
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
from itertools import permutations
import json
from pathlib import Path
import random
import statistics
import time

from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import Response
import aiohttp
import httpx
from prometheus_client import Counter as MetricCounter, Gauge, Histogram, generate_latest, CONTENT_TYPE_LATEST
import database

app = FastAPI()
targets = {"ARGUS":"http://gateway:8000","NGINX":"http://nginx"}
routes = {**targets, "Telemetry": targets["ARGUS"]}
orders = list(permutations(routes))
comparison = Gauge("exam_ablation", "Three-way comparison", ["policy","metric"])
completed = Gauge("exam_ablation_completed", "Three-way trials complete")
counts = MetricCounter("exam_checks","Checked portal responses",["policy","outcome"])
duration = Histogram("exam_duration_seconds","Scheduled arrival to response",["policy"],
                     buckets=(.025,.05,.1,.2,.3,.5,.75,1,1.5,2,3,4,5,6))
summary = Gauge("exam_run","Latest comparison, pooled by policy",["policy","metric"])
stage = Gauge("exam_current","Active trial",["policy"])
distribution = MetricCounter("exam_worker_requests","Successful requests",["policy","worker"])
progress = Gauge("exam_progress","Completed trials")
state = {"status":"idle"}
task = None
runs = Path("/runs")


def schedule(seed):
    rng = random.Random(seed)
    events = []
    for phase,start,seconds,rate in [("steady",0,4,12),("burst",4,12,135),("recovery",16,5,12)]:
        for i in range(seconds*rate):
            events.append((start+(i+rng.random())/rate,phase,f"CS{rng.randint(1,100):04}"))
    return events


def records():
    db = database.connect()
    expected = {}
    with db, db.cursor() as c:
        c.execute("SELECT roll,name,subject,score FROM students JOIN marks USING(roll)")
        for roll,name,subject,score in c:
            expected.setdefault(roll,dict(name=name,scores={}))['scores'][subject] = score
    db.close()
    assert len(expected)==100
    return expected


async def check(client,policy,trial,origin,index,event,expected):
    at,phase,roll = event
    start = time.monotonic()
    outcome,worker,mode = "network_error","",""
    try:
        async with client.post(routes[policy]+"/result",params={"telemetry_only":"true"} if policy=="Telemetry" else {},json=dict(roll=roll,code="2026")) as response:
            outcome = str(response.status)
            if response.status == 200:
                data = await response.json()
        if response.status == 200:
            worker = data['worker']
            mode = response.headers.get('x-argus-mode','')
            if (data['roll']==roll and data['scores']==expected[roll]['scores']
                    and data['name']==expected[roll]['name'] and data['passed']==(min(data['scores'].values())>=40)):
                outcome = "ok"
                distribution.labels(policy,worker).inc()
            else:
                outcome = "wrong_result"
    except (aiohttp.ClientError,asyncio.TimeoutError,KeyError,ValueError) as exc:
        outcome = type(exc).__name__
    latency = time.monotonic()-origin-at
    duration.labels(policy).observe(latency)
    counts.labels(policy,outcome).inc()
    return dict(policy=policy,trial=trial,index=index,scheduled_s=at,phase=phase,roll=roll,
                lag_ms=(start-origin-at)*1000,latency_ms=latency*1000,outcome=outcome,worker=worker,mode=mode)


def summarize(rows):
    latency = [x["latency_ms"] for x in rows]
    return dict(requests=len(rows),failed=sum(r["outcome"]!="ok" for r in rows),
                within_1s=sum(r["outcome"]=="ok" and r["latency_ms"]<=1000 for r in rows),
                p95_ms=statistics.quantiles(latency,n=100,method="inclusive")[94],
                mean_ms=statistics.mean(latency),max_lag_ms=max(r['lag_ms'] for r in rows),
                overrides=sum(r['mode']=='learned' for r in rows))


async def wait_ready(client):
    for _ in range(120):
        h = (await client.get("http://gateway:8000/health")).json()
        if h["agent"] and h["ready"]==[1,2] and h['desired']==2 and all(
                not w['queued'] and not w['elapsed_ms'] and w['cpu']<20 for w in h['workers'].values()):
            await asyncio.sleep(2)
            return
        await asyncio.sleep(.5)
    raise RuntimeError("Pool failed to return to two idle workers")


async def monitor(client,samples,origin):
    while True:
        h = (await client.get("http://gateway:8000/health")).json()
        samples.append(dict(at=time.monotonic()-origin,ready=h['ready'],desired=h['desired'],
                            agent=h['agent'],queued=sum(w['queued'] for w in h['workers'].values())))
        await asyncio.sleep(.25)


async def trial_run(policy,trial,events,expected):
    async with (httpx.AsyncClient(timeout=6) as client,
                aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=800),
                                      timeout=aiohttp.ClientTimeout(total=6,ceil_threshold=10)) as traffic):
        await wait_ready(client)
        samples = []
        origin = time.monotonic()
        started = time.time()
        watcher = asyncio.create_task(monitor(client,samples,origin))
        jobs = []
        stage.labels(policy).set(1)
        try:
            for index,event in enumerate(events):
                await asyncio.sleep(max(0,origin+event[0]-time.monotonic()))
                jobs.append(asyncio.create_task(check(traffic,policy,trial,origin,index,event,expected)))
            rows = await asyncio.gather(*jobs)
            elapsed = time.monotonic()-origin
        finally:
            stage.labels(policy).set(0)
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass
        return rows, dict(policy=policy,trial=trial,started=started,elapsed=elapsed,
                          samples=samples,peak_workers=max(len(h['ready']) for h in samples),
                          ready_seconds=sum(len(a['ready'])*(b['at']-a['at']) for a,b in zip(samples,samples[1:])),
                          **summarize(rows))


def save(path, report):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(report,indent=2))
    tmp.replace(path)


async def run(folder, three_way=False):
    plans = list(enumerate(orders,1)) if three_way else [(1,["ARGUS","NGINX"]),(2,["NGINX","ARGUS"])]
    policies = routes if three_way else targets
    gauge, counter = (comparison,completed) if three_way else (summary,progress)
    try:
        expected = await asyncio.to_thread(records)
        traces = {i:schedule((73000 if three_way else 70000)+i) for i,_ in plans}
        save(folder/"traces.json",traces)
        report = dict(run=folder.name,trace_sha256=hashlib.sha256((folder/"traces.json").read_bytes()).hexdigest(),
                      trials=[],summary={})
        counter.set(0)
        for policy in routes:
            stage.labels(policy).set(0)
        gauge.clear()
        aggregate = {name:[] for name in policies}
        for trial,order in plans:
            for policy in order:
                state.update(policy=policy,trial=trial)
                rows,stats = await trial_run(policy,trial,traces[trial],expected)
                with (folder/f"{trial}-{policy}.csv").open("w",newline="") as stream:
                    writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
                    writer.writeheader()
                    writer.writerows(rows)
                aggregate[policy].extend(rows)
                report["trials"].append(stats)
                stats = summarize(aggregate[policy])
                report['summary'][policy]=stats
                for key,value in stats.items():
                    gauge.labels(policy,key).set(value)
                counter.set(len(report["trials"]))
                save(folder/"report.json",report)
                print(policy,trial,stats,flush=True)
        async with httpx.AsyncClient() as client:
            await wait_ready(client)
        report["restored"]=True
        save(folder/"report.json",report)
        save(runs/("ablation.json" if three_way else "latest.json"),report)
        state.update(status="finished",summary=report["summary"])
    except Exception as exc:
        state.update(status="failed",error=str(exc))
        raise


@app.post("/run")
async def start(x_argus_demo: str = Header(), three_way: bool = False):
    global task
    if x_argus_demo!="start" or task and not task.done():
        raise HTTPException(409,"Invalid command or comparison already active")
    folder = runs/datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    folder.mkdir()
    state.clear()
    state.update(status="running",run=folder.name,three_way=three_way)
    task = asyncio.create_task(run(folder,three_way))
    return state


@app.get("/status")
async def status():
    return state


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(),media_type=CONTENT_TYPE_LATEST)


@app.get("/")
async def controls():
    return Response(Path("controls.html").read_text(),media_type="text/html")


@app.on_event("startup")
async def restore_summary():
    latest = runs/"latest.json"
    if latest.exists():
        report = json.loads(latest.read_text())
        state.update(status="finished",run=report["run"],summary=report["summary"])
        for name,values in report["summary"].items():
            for key,value in values.items():
                summary.labels(name,key).set(value)
        progress.set(4)
    ablation = runs/"ablation.json"
    if ablation.exists():
        result = json.loads(ablation.read_text())
        for name, values in result["summary"].items():
            for key, value in values.items():
                comparison.labels(name,key).set(value)
        completed.set(len(result["trials"]))
        if not latest.exists() or result["run"] > state["run"]:
            state.update(status="finished",run=result["run"],summary=result["summary"],three_way=True)
