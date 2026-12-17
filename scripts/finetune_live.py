"""Bounded seeded HTTP fine-tuning, separate from the fixed evaluation trace."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import random
import time
import urllib.error
import urllib.request

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--requests',type=int,default=1800)
parser.add_argument('--seed',type=int,default=3007)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
args.output.mkdir(parents=True,exist_ok=True)
ROUTER='http://localhost:18010'
AGENT='http://localhost:19000'

def http(url,payload=None,timeout=15):
    request=urllib.request.Request(url,data=json.dumps(payload).encode() if payload is not None else None,
                                  headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=timeout) as response:return json.load(response)

def send(index,work_ms):
    started=time.monotonic()
    try:
        result=http(ROUTER+'/process?policy=argus&learn=true',{'request_id':f'train-v2-{index}','work_ms':work_ms})
        return {'index':index,'work_ms':work_ms,'success':result.get('status')=='ok',
                'server':result.get('server'),'client_latency_ms':(time.monotonic()-started)*1000}
    except Exception as exc:
        return {'index':index,'work_ms':work_ms,'success':False,'error':repr(exc),
                'client_latency_ms':(time.monotonic()-started)*1000}

before=http(AGENT+'/stats')
assert before['schema']=='argus-v2-shared-25'
http(AGENT+'/evaluation',{'enabled':False})
rng=random.Random(args.seed)
trace=[]
at=0.0
for index in range(args.requests):
    if index%100==0:
        rate=rng.choice([5,9,14,20])
        base=rng.choice([80,180,350,650])
    at+=rng.expovariate(rate)
    work_ms=max(20,min(1000,int(rng.lognormvariate(__import__('math').log(base),.3))))
    trace.append({'at':at,'work_ms':work_ms})
origin=time.monotonic()
print(f'HTTP_TRAINING_START seed={args.seed} requests={len(trace)} scheduled_seconds={at:.1f}',flush=True)
with ThreadPoolExecutor(max_workers=128) as pool:
    futures=[]
    for index,event in enumerate(trace):
        wait=origin+event['at']-time.monotonic()
        if wait>0:time.sleep(wait)
        futures.append(pool.submit(send,index,event['work_ms']))
        if index and index%300==0:
            stats=http(AGENT+'/stats')
            print(f'PROGRESS submitted={index} observations={stats["observations"]} updates={stats["total_updates"]}',flush=True)
    rows=[future.result() for future in as_completed(futures)]
# A drained queue can have one transition currently being processed. Check the observation count.
deadline=time.monotonic()+120
while time.monotonic()<deadline:
    health=http(ROUTER+'/health')
    stats=http(AGENT+'/stats')
    if not any(health['inflight']) and health['training_queue']==0 and stats['observations']>=before['observations']+len(rows):
        break
    time.sleep(.5)
else:raise RuntimeError('Training transitions did not all reach the agent')
after=http(AGENT+'/stats')
frozen=http(AGENT+'/evaluation',{'enabled':True})
report={'seed':args.seed,'requests':len(rows),'success':sum(row['success'] for row in rows),
        'failed':sum(not row['success'] for row in rows),'elapsed_seconds':time.monotonic()-origin,
        'before':before,'after':after,'frozen':frozen,'trace':trace,'requests_detail':sorted(rows,key=lambda row:row['index']),
        'note':'Real HTTP fine-tuning on a separate randomized trace. Evaluation has not run. No fallback policy.'}
(args.output/'live-finetuning.json').write_text(json.dumps(report,indent=2))
print('HTTP_TRAINING_COMPLETE '+json.dumps({key:report[key] for key in ['requests','success','failed','elapsed_seconds','frozen']}),flush=True)
