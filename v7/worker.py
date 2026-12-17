"""Single execution slot with nonblocking health probes and FIFO admission."""
import asyncio
import hmac
import socket
import time
from contextlib import asynccontextmanager

import psutil
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import database

process = psutil.Process()
process.cpu_percent()
slot = asyncio.Lock()
pending = {}
active = None
completed = 0
service = 35.0
db = None


@asynccontextmanager
async def lifespan(app):
    global db
    db = database.connect()
    db.autocommit = True
    yield
    db.close()


app = FastAPI(lifespan=lifespan)


class Lookup(BaseModel):
    roll: str = Field(pattern=r"^CS[0-9]{4}$")
    code: str = Field(pattern=r"^[0-9]{4}$")


def query(lookup):
    global db
    if db.closed:
        db = database.connect()
        db.autocommit = True
    with db.cursor() as cursor:
        cursor.execute("""SELECT name,code_hash,subject,score FROM students JOIN marks USING(roll)
                          WHERE roll=%s ORDER BY subject""", (lookup.roll,))
        rows = cursor.fetchall()
    actual = database.verify_code(lookup.code, lookup.roll)
    if not rows or not hmac.compare_digest(rows[0][1], actual):
        raise HTTPException(403, "Check the roll number and access code.")
    scores = {r[2]: r[3] for r in rows}
    return dict(roll=lookup.roll, name=rows[0][0], scores=scores,
                passed=min(scores.values()) >= 40, worker=socket.gethostname())


@app.get("/")
async def home():
    return FileResponse("index.html")


@app.post("/result")
async def result(lookup: Lookup):
    global active, completed, service
    token = object()
    pending[token] = time.monotonic()
    try:
        async with slot:
            pending.pop(token)
            active = time.monotonic()
            try:
                return await asyncio.to_thread(query, lookup)
            except database.psycopg2.Error:
                db.close()
                raise HTTPException(503, "Database unavailable")
            finally:
                service = .8*service + .2*(time.monotonic()-active)*1000
                active = None
                completed += 1
    finally:
        pending.pop(token, None)


def db_ready():
    with database.connect() as probe:
        with probe.cursor() as cursor:
            cursor.execute("SELECT 1 FROM students LIMIT 1")
            return bool(cursor.fetchone())


@app.get("/health")
async def health():
    ready = await asyncio.to_thread(db_ready)
    now = time.monotonic()
    return dict(ready=ready, cpu=process.cpu_percent(), rss=process.memory_info().rss,
                queued=len(pending), elapsed_ms=0 if active is None else (now-active)*1000,
                oldest_ms=(now-next(iter(pending.values()),now))*1000,
                completed=completed, service=service, timestamp=time.time())
