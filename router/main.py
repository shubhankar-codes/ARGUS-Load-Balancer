import os
import time
import asyncio
import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Histogram, generate_latest
from starlette.responses import PlainTextResponse
import redis.asyncio as aioredis

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")
GPU_AGENT_URL = os.getenv("GPU_AGENT_URL", "http://gpu-agent:9000")
SERVER_URLS = [f"http://server{i}:8000{i}" for i in range(1, 6)]

# Prometheus
routed_total = Counter("router_requests_total", "Routed requests", ["server_id"])
routing_lat = Histogram("routing_latency_seconds", "Routing overhead")

redis_client = None

@app.on_event("startup")
async def startup():
    global redis_client
    redis_client = aioredis.from_url(REDIS_URL, decode_responses=True)
    print("✅ Router connected to Redis and ready")

async def build_state() -> list:
    """Build 20-dimensional state vector from Redis"""
    state = []
    for i in range(1, 6):
        cpu = float(await redis_client.get(f"server:{i}:cpu") or 100) / 100
        queue = min(float(await redis_client.get(f"server:{i}:queue") or 10), 10) / 10
        latency = min(float(await redis_client.get(f"server:{i}:latency") or 1000), 1000) / 1000
        errors = float(await redis_client.get(f"server:{i}:errors") or 1)
        state += [cpu, queue, latency, errors]
    return state

def compute_reward(latency_ms: float, success: bool) -> float:
    base = max(-1.0, 1.0 - latency_ms / 100)
    penalty = 0 if success else 0.5
    return max(-1.0, base - penalty)

@app.post("/process")
async def route_request(request: Request):
    body = await request.json()

    # 1. Build state from Redis
    with routing_lat.time():
        state = await build_state()

    # 2. Get routing decision from GPU agent
    async with httpx.AsyncClient(timeout=1.0) as client:
        pred = await client.post(f"{GPU_AGENT_URL}/predict", json={
            "cpus": state[0::4],
            "queues": state[1::4],
            "latencies": state[2::4],
            "errors": state[3::4]
        })
    action = pred.json()["action"]

    # 3. Route request to chosen server
    target = SERVER_URLS[action]
    t0 = time.monotonic()

    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            resp = await client.post(f"{target}/process", json=body)
            latency = (time.monotonic() - t0) * 1000
            success = resp.status_code == 200
        except Exception as e:
            print(f"UPSTREAM ERROR: {repr(e)}")
            latency = (time.monotonic() - t0) * 1000
            success = False

    routed_total.labels(str(action + 1)).inc()

    # 4. Train GPU agent with reward
    reward = compute_reward(latency, success)
    next_state = await build_state()

    async with httpx.AsyncClient(timeout=1.0) as client:
        await client.post(f"{GPU_AGENT_URL}/train", json={
            "state": state,
            "action": action,
            "reward": reward,
            "next_state": next_state
        })

    if success:
        return JSONResponse(resp.json())
    return JSONResponse({"error": "upstream failed"}, status_code=502)

@app.get("/health")
async def health():
    return {"status": "ok", "gpu_agent": GPU_AGENT_URL}

@app.get("/metrics")
async def metrics():
    return PlainTextResponse(generate_latest())