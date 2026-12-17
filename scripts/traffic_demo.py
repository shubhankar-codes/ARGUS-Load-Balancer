"""Bounded five-minute ARGUS live demo. Run with Python 3; Ctrl+C stops traffic."""
import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import time
import urllib.request

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', default='http://localhost:18010/process')
parser.add_argument('--grafana', default='http://localhost:13000')
parser.add_argument('--seconds-per-phase', type=int, default=60)
args = parser.parse_args()
if not 1 <= args.seconds_per_phase <= 600:
    parser.error('--seconds-per-phase must be between 1 and 600')

phases = [('Steady traffic', 4, 100), ('Traffic spike', 18, 600),
          ('Recovery', 4, 100), ('Second spike', 18, 600), ('Recovery and finish', 4, 100)]

def send(index, work_ms):
    started = time.monotonic()
    try:
        request = urllib.request.Request(args.url,
            data=json.dumps({'request_id':f'live-{index}', 'work_ms':work_ms}).encode(),
            headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(request, timeout=12) as response:
            payload = json.load(response)
        return payload.get('status') == 'ok', payload.get('server','?'), time.monotonic()-started
    except Exception as exc:
        return False, type(exc).__name__, time.monotonic()-started

def annotate(label):
    try:
        request = urllib.request.Request(args.grafana+'/api/annotations',
            data=json.dumps({'dashboardUID':'argus-overview', 'time':int(time.time()*1000),
                             'tags':['ARGUS demo'], 'text':label}).encode(),
            headers={'Content-Type':'application/json', 'Authorization':'Basic '+base64.b64encode(b'admin:argus123').decode()})
        with urllib.request.urlopen(request,timeout=3):
            pass
    except Exception:
        pass  # Traffic generation does not depend on annotation permissions.

stats = Counter()
servers = Counter()
pending = set()
index = 0
start = time.monotonic()

def collect():
    for future in list(pending):
        if future.done():
            ok, server, latency = future.result()
            pending.remove(future)
            stats['ok' if ok else 'failed'] += 1
            if ok:
                servers[server] += 1
            stats['latency_ms'] += latency*1000

print(f'Demo started: {args.url}; five phases of {args.seconds_per_phase}s; max 48 in-flight requests',flush=True)
try:
    with ThreadPoolExecutor(max_workers=48) as pool:
        for label, rate, work_ms in phases:
            print(f'PHASE: {label}; offered {rate} requests/s; service delay {work_ms}ms',flush=True)
            annotate(f'{label}: {rate} requests/s, {work_ms}ms service delay')
            phase_start = time.monotonic()
            next_send = phase_start
            next_report = phase_start+10
            while time.monotonic()-phase_start < args.seconds_per_phase:
                collect()
                now = time.monotonic()
                if now >= next_send:
                    if len(pending)<48:
                        index += 1
                        pending.add(pool.submit(send,index,work_ms))
                    else:
                        stats['skipped_at_cap'] += 1
                    next_send = max(next_send+1/rate,now)
                if now >= next_report:
                    print(f'{int(now-start)}s: success={stats["ok"]}, failed={stats["failed"]}, in_flight={len(pending)}, skipped={stats["skipped_at_cap"]}, per_server={dict(servers)}',flush=True)
                    next_report = now+10
                time.sleep(0.01)
        for future in pending:
            future.result()
        collect()
except KeyboardInterrupt:
    print('Stopped by user.',flush=True)
finally:
    annotate('Traffic demo stopped')
    count = stats['ok']+stats['failed']
    print(f'FINISHED: success={stats["ok"]}, failed={stats["failed"]}, skipped={stats["skipped_at_cap"]}, mean client latency={stats["latency_ms"]/max(1,count):.1f}ms, per_server={dict(servers)}',flush=True)
