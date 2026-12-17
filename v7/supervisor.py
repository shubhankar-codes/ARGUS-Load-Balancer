"""One supervisor per worker slot. The actual portal process is started on demand."""
import asyncio
import subprocess
import sys
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

child = None
lock = asyncio.Lock()


async def stop():
    if child and child.poll() is None:
        child.terminate()
        try:
            await asyncio.to_thread(child.wait, timeout=12)
        except subprocess.TimeoutExpired:
            child.kill()
            await asyncio.to_thread(child.wait)


@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(timeout=.45) as app.state.client:
        yield
        await stop()


app = FastAPI(lifespan=lifespan)


@app.post("/power/{enabled}")
async def power(enabled: bool):
    global child
    async with lock:
        if enabled:
            if not child or child.poll() is not None:
                child = subprocess.Popen([sys.executable, "-m", "uvicorn", "worker:app",
                                          "--host", "0.0.0.0", "--port", "8000", "--no-access-log"])
        else:
            await stop()
        return {"enabled": enabled}


@app.get("/health")
async def health():
    if not child or child.poll() is not None:
        return {"ready": False, "running": False}
    try:
        result = await app.state.client.get("http://127.0.0.1:8000/health")
        result.raise_for_status()
        return dict(result.json(), running=True)
    except httpx.HTTPError:
        return {"ready": False, "running": True}
