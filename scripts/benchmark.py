"""Replay one fixed open-loop HTTP trace across ARGUS, RR and LC, three rotated trials."""
import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import csv
import hashlib
import json
from pathlib import Path
import statistics
import time
import urllib.error
import urllib.request

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--router',default='http://localhost:18010')
parser.add_argument('--agent',default='http://localhost:19000')
parser.add_argument('--grafana',default='http://localhost:13000')
parser.add_argument('--backend-port-base',type=int,default=18000)
parser.add_argument('--repeats',type=int,default=3)
parser.add_argument('--output',type=Path,required=True)
args = parser.parse_args()
args.output.mkdir(parents=True,exist_ok=True)
POLICIES = ['round_robin','least_connections','argus']
PHASES = [('steady',10,4,100),('spike',15,18,600),('recovery',10,4,100)]
trace=[]
offset=0
for phase,seconds,rate,work_ms in PHASES:
    for index in range(seconds*rate):
        trace.append({'at':offset+index/rate,'phase':phase,'work_ms':work_ms})
    offset+=seconds
TRACE_HASH=hashlib.sha256(json.dumps(trace,sort_keys=True).encode()).hexdigest()

def http(url,payload=None,timeout=15,auth=False):
    headers={'Content-Type':'application/json'}
    if auth:
        headers['Authorization']='Basic '+base64.b64encode(b'admin:argus123').decode()
    request=urllib.request.Request(url,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
    with urllib.request.urlopen(request,timeout=timeout) as response:
        return json.load(response)

def annotation(text):
    try:
        http(args.grafana+'/api/annotations',{'dashboardUID':'argus-comparison','time':int(time.time()*1000),
             'tags':['ARGUS benchmark'],'text':text},auth=True)
    except Exception:
        pass

def percentile(values,q):
    if not values:
        return None
    values=sorted(values)
    at=(len(values)-1)*q
    lo=int(at)
    hi=min(lo+1,len(values)-1)
    return values[lo]+(values[hi]-values[lo])*(at-lo)

def summarize(rows,elapsed):
    ok=[r for r in rows if r['success']]
    all_lat=[r['latency_ms'] for r in rows]
    ok_lat=[r['latency_ms'] for r in ok]
    return {'offered':len(rows),'success':len(ok),'failed':len(rows)-len(ok),
            'failure_percent':100*(len(rows)-len(ok))/len(rows),'elapsed_seconds':elapsed,
            'successful_throughput':len(ok)/elapsed,
            'mean_ms':statistics.mean(all_lat),'p50_ms':percentile(all_lat,.5),
            'p95_ms':percentile(all_lat,.95),'p99_ms':percentile(all_lat,.99),
            'successful_p95_ms':percentile(ok_lat,.95),
            'max_dispatch_lag_ms':max(r['dispatch_lag_ms'] for r in rows),
            'server_distribution':dict(Counter(r['server'] for r in ok))}

def idle_and_reset():
    deadline=time.monotonic()+150
    stable=0
    while time.monotonic()<deadline:
        states=[http(f'http://localhost:{args.backend_port_base+i}/health') for i in range(1,6)]
        busy=any(s['waiting'] or s['active'] for s in states) or any(http(args.router+'/health')['inflight'])
        stable=0 if busy else stable+1
        if stable>=3:
            break
        time.sleep(.5)
    else:
        raise RuntimeError('Workers failed to drain; refusing to contaminate the next trial')
    for i in range(1,6):
        http(f'http://localhost:{args.backend_port_base+i}/benchmark/reset',{})
    http(args.router+'/benchmark/reset',{})
    time.sleep(1)  # Allow the same empty-state telemetry to propagate.

def send(policy,trial,index,event,origin):
    scheduled=origin+event['at']
    actual=time.monotonic()
    success=False
    status=0
    server='unknown'
    error=''
    try:
        request=urllib.request.Request(args.router+f'/process?policy={policy}&learn=false',
            data=json.dumps({'request_id':f'bench-{trial}-{index}','work_ms':event['work_ms']}).encode(),
            headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(request,timeout=12) as response:
            result=json.load(response)
            status=response.status
            success=status==200 and result.get('status')=='ok'
            server=str(result.get('server','unknown'))
    except urllib.error.HTTPError as exc:
        status=exc.code
        error=exc.read().decode()[:200]
    except Exception as exc:
        error=repr(exc)
    finished=time.monotonic()
    return {'policy':policy,'trial':trial,'index':index,'phase':event['phase'],
            'scheduled_s':event['at'],'work_ms':event['work_ms'],'success':success,
            'http_status':status,'server':server,'latency_ms':(finished-scheduled)*1000,
            'wire_latency_ms':(finished-actual)*1000,'dispatch_lag_ms':(actual-scheduled)*1000,
            'finished_s':finished-origin,'error':error}

before=http(args.agent+'/stats')
frozen=http(args.agent+'/evaluation',{'enabled':True})
report={'started_utc':datetime.now(timezone.utc).isoformat(),'trace_sha256':TRACE_HASH,
        'trace':trace,'nominal_trial_seconds':offset,'requests_per_trial':len(trace),
        'frozen_model':frozen,'prior_agent_stats':before,'phases':PHASES,'runs':[],
        'method':'Same open-loop trace; three rotated policy orders; shared proxy, backends, telemetry and 5s upstream timeout. No learning/exploration; workers drained and telemetry reset between runs. Client latency includes dispatch lag and failed responses. Throughput uses successes / max(nominal duration, final response time).'}
all_rows=[]
try:
    for trial in range(1,args.repeats+1):
        rotation=(trial-1)%3
        order=POLICIES[rotation:]+POLICIES[:rotation]
        for policy in order:
            idle_and_reset()
            stats=http(args.agent+'/stats')
            assert stats['model_sha256']==frozen['model_sha256'] and stats['evaluation_mode']
            print(f'START trial={trial} policy={policy} requests={len(trace)} trace={TRACE_HASH[:12]}',flush=True)
            annotation(f'Trial {trial}: {policy}; fixed {len(trace)}-request replay')
            origin=time.monotonic()
            futures=[]
            with ThreadPoolExecutor(max_workers=128) as pool:
                for index,event in enumerate(trace):
                    remaining=origin+event['at']-time.monotonic()
                    if remaining>0:
                        time.sleep(remaining)
                    futures.append(pool.submit(send,policy,trial,index,event,origin))
                rows=[future.result() for future in as_completed(futures)]
            elapsed=max(offset,max(row['finished_s'] for row in rows))
            rows.sort(key=lambda r:r['index'])
            all_rows.extend(rows)
            summary=summarize(rows,elapsed)
            summary.update({'trial':trial,'policy':policy,'trace_sha256':TRACE_HASH})
            report['runs'].append(summary)
            http(args.router+'/benchmark/results',{key:summary[key] for key in ['policy','trial','p50_ms','p95_ms','p99_ms','successful_throughput','success','failed']})
            print('RESULT '+json.dumps(summary),flush=True)
            (args.output/'benchmark-results.json').write_text(json.dumps(report,indent=2))
    after=http(args.agent+'/stats')
    assert after['model_sha256']==frozen['model_sha256'] and after['total_updates']==frozen['total_updates']
    report['final_agent_stats']=after
    report['aggregate']={}
    for policy in POLICIES:
        rows=[row for row in all_rows if row['policy']==policy]
        runs=[run for run in report['runs'] if run['policy']==policy]
        summary=summarize(rows,sum(run['elapsed_seconds'] for run in runs))
        summary['trial_p95_range_ms']=[min(run['p95_ms'] for run in runs),max(run['p95_ms'] for run in runs)]
        summary['trial_throughput_range']=[min(run['successful_throughput'] for run in runs),max(run['successful_throughput'] for run in runs)]
        summary['mean_trial_p95_ms']=statistics.mean(run['p95_ms'] for run in runs)
        report['aggregate'][policy]=summary
    report['finished_utc']=datetime.now(timezone.utc).isoformat()
    print('AGGREGATE '+json.dumps(report['aggregate']),flush=True)
finally:
    http(args.agent+'/evaluation',{'enabled':before['evaluation_mode']})
    (args.output/'benchmark-results.json').write_text(json.dumps(report,indent=2))
    if all_rows:
        with (args.output/'benchmark-requests.csv').open('w',newline='') as file:
            writer=csv.DictWriter(file,fieldnames=list(all_rows[0]))
            writer.writeheader()
            writer.writerows(all_rows)
    annotation('Benchmark complete; previous model learning mode restored')
