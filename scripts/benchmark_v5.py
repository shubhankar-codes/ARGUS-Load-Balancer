"""Frozen-model comparison with an identical request trace and controlled server conditions."""
import argparse
import os
import base64
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime,timezone
import csv
import hashlib
import json
from pathlib import Path
import statistics
import threading
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
BACKEND_URL_TEMPLATE='http://localhost:{port}'
def backend_url(worker,port_base):return BACKEND_URL_TEMPLATE.format(worker=worker,port=port_base+worker)

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
def http(url,payload=None,auth=False):
    headers={'Content-Type':'application/json'}
    if auth:headers['Authorization']='Basic '+base64.b64encode(b'admin:argus123').decode()
    req=urllib.request.Request(url,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
    with urllib.request.urlopen(req,timeout=15) as response:return json.load(response)

def percentile(values,q):
    values=sorted(values)
    if not values:return None
    at=(len(values)-1)*q;lower=int(at);upper=min(lower+1,len(values)-1)
    return values[lower]+(values[upper]-values[lower])*(at-lower)

def summarize(rows,elapsed):
    ok=[r for r in rows if r['success']]
    lat=[r['latency_ms'] for r in rows]
    return {'offered':len(rows),'success':len(ok),'failed':len(rows)-len(ok),
        'failure_percent':100*(len(rows)-len(ok))/len(rows),'mean_cost':statistics.mean(min(5000,max(0,r['latency_ms']))/1000+.15*(min(5000,max(0,r['latency_ms']))/1000)**2+(0 if r['success'] else 5) for r in rows),'elapsed_seconds':elapsed,
        'successful_throughput':len(ok)/elapsed,'mean_ms':statistics.mean(lat),
        'p50_ms':percentile(lat,.5),'p95_ms':percentile(lat,.95),'p99_ms':percentile(lat,.99),
        'successful_p95_ms':percentile([r['latency_ms'] for r in ok],.95),
        'sla_1s_success':sum(r['success'] and r['latency_ms']<=1000 for r in rows),
        'max_dispatch_lag_ms':max(r['dispatch_lag_ms'] for r in rows),
        'server_counts':dict(Counter(r['server'] for r in rows)),
        'successful_server_counts':dict(Counter(r['server'] for r in ok))}

def drain(router,backend_base):
    begun=time.monotonic();stable=0
    while time.monotonic()-begun<150:
        states=[http(backend_url(i,backend_base)+'/health') for i in range(1,6)]
        busy=any(s['waiting'] or s['active'] for s in states) or any(http(router+'/health')['inflight'])
        stable=0 if busy else stable+1
        if stable>=3:return states,time.monotonic()-begun
        time.sleep(.5)
    raise RuntimeError('Workers did not drain: refusing to mix trials')

def send(router,scenario,policy,trial,index,event,origin):
    scheduled=origin+event['at'];actual=time.monotonic()
    result={};status=0;success=False;server='unknown';error='';response_headers={}
    try:
        req=urllib.request.Request(router+f'/process?policy={policy}&learn=false&scenario={scenario}',
            data=json.dumps({'request_id':f'conditions-{trial}-{index}','work_ms':event['work_ms']}).encode(),
            headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=12) as response:
            response_headers={k.lower():v for k,v in response.headers.items()};result=json.load(response);status=response.status
            success=status==200 and result.get('status')=='ok';server=str(result.get('server','unknown'))
    except urllib.error.HTTPError as exc:
        response_headers={k.lower():v for k,v in exc.headers.items()};status=exc.code;server=exc.headers.get('X-ARGUS-Server','unknown');error=exc.read().decode()[:200]
    except Exception as exc:error=repr(exc)
    finished=time.monotonic()
    return {'scenario':scenario,'policy':policy,'trial':trial,'index':index,'phase':event['phase'],
        'scheduled_s':event['at'],'work_ms':event['work_ms'],'success':success,'http_status':status,
        'server':server,'latency_ms':(finished-scheduled)*1000,'wire_latency_ms':(finished-actual)*1000,
        'dispatch_lag_ms':(actual-scheduled)*1000,'finished_s':finished-origin,'error':error,
        'argus_mode':response_headers.get('x-argus-mode',''),'baseline_server':response_headers.get('x-argus-baseline',''),'gain_lcb':response_headers.get('x-argus-gain',''),
        'chosen_finish_ms':response_headers.get('x-argus-finish',''),'baseline_finish_ms':response_headers.get('x-argus-baseline-finish',''),
        'response_scenario':result.get('scenario',''),'worker_capacity':result.get('worker_capacity',''),
        'service_factor':result.get('service_factor',''),'service_started_s':result.get('service_started_s',''),
        'service_ms':result.get('service_ms','')}

def snapshot_at(epoch,target,backend_base,condition,output):
    time.sleep(max(0,epoch+target-time.time()))
    for worker in range(1,6):
        try:
            health=http(backend_url(worker,backend_base)+'/health')
            relative=health['server_now']-epoch
            expected=float(condition.get('base_multipliers',[1]*5)[worker-1])
            for window in condition['slowdowns'].get(str(worker),[]):
                if window['start_s']<=relative<window['end_s']:expected*=window['multiplier']
            if abs(relative-target)>1.0:raise AssertionError('Observer was delayed by more than 1 second')
            assert health['profile']['workers']==condition['workers'][worker-1]
            assert health['profile']['epoch']==epoch
            assert health['current_factor']==expected
            output.append({'target_s':target,'worker':worker,'relative_s':relative,'verified':True,'health':health})
        except Exception as exc:output.append({'target_s':target,'worker':worker,'verified':False,'error':repr(exc)})

def annotate(grafana,text,when=None):
    try:http(grafana+'/api/annotations',{'dashboardUID':'argus-v5-unseen','time':int((when or time.time())*1000),'tags':['ARGUS controlled experiment'],'text':text},auth=True)
    except Exception:pass

def checked_clock_sample(sent_wall,received_wall,roundtrip_mono,server_now):
    if not 0<=roundtrip_mono<=.25:raise ValueError('Clock probe round trip exceeded 250ms')
    if abs((received_wall-sent_wall)-roundtrip_mono)>.1:raise ValueError('Host pause or wall-clock discontinuity during clock probe')
    skew=server_now-(sent_wall+received_wall)/2
    if abs(skew)>=.25:raise ValueError(f'Unaligned worker clock: {skew}')
    return skew


def checked_trial_elapsed(epoch,origin,wall_now,mono_now):
    difference=(wall_now-epoch)-(mono_now-origin)
    if abs(difference)>=.25:raise ValueError('Host pause or wall-clock discontinuity during trial')
    return difference


def write_partial(output,report,rows):
    (output/'conditions-results.json.tmp').write_text(json.dumps(report,indent=2))
    os.replace(output/'conditions-results.json.tmp',output/'conditions-results.json')
    if rows:
        with (output/'conditions-requests.csv.tmp').open('w',newline='') as file:
            writer=csv.DictWriter(file,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        os.replace(output/'conditions-requests.csv.tmp',output/'conditions-requests.csv')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--development',action='store_true')
    parser.add_argument('--training-manifest',type=Path,default=Path(os.getenv('ARGUS_TRAINING_MANIFEST','../../outputs/retraining-v5/training-final.json')))
    parser.add_argument('--plan',type=Path,default=ROOT/'experiments/v5-unseen-container.json')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--router',default=os.getenv('ARGUS_BENCHMARK_ROUTER','http://localhost:18010'))
    parser.add_argument('--agent',default=os.getenv('ARGUS_BENCHMARK_AGENT','http://localhost:19000'))
    parser.add_argument('--grafana',default=os.getenv('ARGUS_BENCHMARK_GRAFANA','http://localhost:13000'))
    parser.add_argument('--backend-url-template',default=os.getenv('ARGUS_BENCHMARK_BACKENDS','http://localhost:{port}'))
    parser.add_argument('--backend-port-base',type=int,default=18000)
    args=parser.parse_args();BACKEND_URL_TEMPLATE=args.backend_url_template;args.output.mkdir(parents=True,exist_ok=True)
    if (args.output/'conditions-results.json').exists():parser.error('Use a new output directory to preserve previous results')
    training=json.loads(args.training_manifest.read_text());plan=json.loads(args.plan.read_text())
    assert plan['repeats']==1
    assert plan==json.loads((args.training_manifest.parent/('calibration-plan-locked.json' if args.development else 'test-plan-locked.json')).read_text())
    assert len(set(plan['validation_seeds']) & set(plan['test_seeds']))==0
    for condition in plan['scenarios']:assert digest(condition['trace'])==condition['trace_sha256']
    (args.output/'plan-frozen.json').write_text(json.dumps(plan,indent=2))
    before=http(args.agent+'/stats');frozen=http(args.agent+'/evaluation',{'enabled':True})
    assert frozen['model_sha256']==training['frozen']['model_sha256']
    original_profiles=[http(backend_url(i,args.backend_port_base)+'/health')['profile'] for i in range(1,6)]
    report={'started_utc':datetime.now(timezone.utc).isoformat(),'test_traces':{c['case_id']:c['trace'] for c in plan['scenarios']},
        'plan':plan,'plan_sha256':digest(plan),'frozen_model':frozen,'original_profiles':original_profiles,
        'controller':os.getenv('ARGUS_BENCHMARK_CONTROLLER','host'),'prior_agent_stats':before,'development_only':args.development,'runs':[],'training_provenance':training['frozen'],
        'method':'Four independent locked unseen randomized open-loop traces per category, identical across four policies; 5s proxy and 12s client timeout; 128 load threads; 4 independent paired traces per category, four-position policy rotation. Wall-clock fault schedules relative to a shared future epoch. Frozen v5 model, capacity and measured-speed features, no oracle schedules; explicit heuristic guard and equivalent unique-action fast path; no learning during tests. All controls restore after draining. Throughput excludes post-timeout backend drain, as in the original benchmark.'}
    rows=[];policies=plan['policies']
    try:
        for condition in plan['scenarios']:
            scenario=condition['name'];condition_hash=digest(condition);trace=condition['trace']
            for trial in [condition['trial']]:
                rotation=(trial-1)%len(policies);order=policies[rotation:]+policies[:rotation]
                for policy in order:
                    drain(args.router,args.backend_port_base)
                    http(args.router+'/benchmark/reset',{})
                    acknowledgements=[]
                    for setup_attempt in range(1,21):
                        epoch=time.time()+3;acknowledgements=[]
                        try:
                            for worker in range(1,6):
                                profile={'scenario':scenario,'workers':condition['workers'][worker-1],
                                         'base_multiplier':condition.get('base_multipliers',[1]*5)[worker-1],
                                         'epoch':epoch,'slowdowns':condition['slowdowns'].get(str(worker),[])}
                                sent=time.time();sent_mono=time.monotonic()
                                ack=http(backend_url(worker,args.backend_port_base)+'/benchmark/profile',profile)
                                received=time.time();roundtrip=time.monotonic()-sent_mono
                                assert ack['profile']==profile
                                skew=checked_clock_sample(sent,received,roundtrip,ack['server_now'])
                                acknowledgements.append({'worker':worker,'clock_skew_estimate_s':skew,'roundtrip_s':roundtrip,
                                                         'wall_roundtrip_s':received-sent,**ack})
                            if epoch-time.time()<=1:raise ValueError('Insufficient fresh epoch lead time')
                            break
                        except ValueError as exc:
                            report.setdefault('clock_setup_retries',[]).append({'scenario':scenario,'trial':trial,'policy':policy,
                                'attempt':setup_attempt,'reason':str(exc),'no_traffic_sent':True})
                            print('CLOCK_RESTAGE '+str(exc),flush=True)
                            if setup_attempt==20:raise
                            time.sleep(.2)
                    stats=http(args.agent+'/stats')
                    assert stats['evaluation_mode'] and stats['model_sha256']==frozen['model_sha256']
                    assert stats['total_updates']==frozen['total_updates'] and stats['observations']==frozen['observations']
                    assert epoch-time.time()>.25,'Clock setup became stale before traffic'
                    print(f'START scenario={scenario} trial={trial} policy={policy} requests={len(trace)} workers={condition["workers"]}',flush=True)
                    def post_annotations(scenario=scenario,trial=trial,policy=policy,epoch=epoch,windows_by_worker=condition["slowdowns"]):
                        annotate(args.grafana,f'{scenario}; trial {trial}; {policy}',epoch)
                        for worker,windows in windows_by_worker.items():
                            for window in windows:
                                annotate(args.grafana,f'{scenario} {policy}: worker {worker} slows {window["multiplier"]}x',epoch+window['start_s'])
                                annotate(args.grafana,f'{scenario} {policy}: worker {worker} recovers',epoch+window['end_s'])
                    threading.Thread(target=post_annotations,daemon=True).start()
                    observation=[]
                    observers=[threading.Thread(target=snapshot_at,args=(epoch,target,args.backend_port_base,condition,observation)) for target in plan['observation_times_s']]
                    for thread in observers:thread.start()
                    origin=time.monotonic()+(epoch-time.time())
                    futures=[]
                    with ThreadPoolExecutor(max_workers=128) as pool:
                        for index,event in enumerate(trace):
                            remaining=origin+event['at']-time.monotonic()
                            if remaining>0:time.sleep(remaining)
                            futures.append(pool.submit(send,args.router,scenario,policy,trial,index,event,origin))
                        current=sorted([future.result() for future in as_completed(futures)],key=lambda r:r['index'])
                    for thread in observers:thread.join()
                    assert len(observation)==10 and all(item['verified'] for item in observation),observation
                    wall_monotonic_delta=checked_trial_elapsed(epoch,origin,time.time(),time.monotonic())
                    elapsed=max(condition['duration_s'],max(row['finished_s'] for row in current))
                    for row in current:
                        if row['success']:
                            assert row['response_scenario']==scenario
                            assert int(row['worker_capacity'])==condition['workers'][int(row['server'])-1]
                    after_workers,drain_seconds=drain(args.router,args.backend_port_base)
                    summary=summarize(current,elapsed)
                    summary.update({'scenario':scenario,'policy':policy,'trial':trial,'trace_sha256':digest(trace),
                         'wall_monotonic_delta_s':wall_monotonic_delta,'condition_sha256':condition_hash,'case_id':condition['case_id'],'seed':condition['seed'],'epoch':epoch,'acknowledgements':acknowledgements,
                         'observations':sorted(observation,key=lambda item:(item['target_s'],item['worker'])),
                         'post_trial_workers':after_workers,'post_response_drain_seconds':drain_seconds})
                    report['runs'].append(summary);rows.extend(current)
                    payload={key:summary[key] for key in ['scenario','policy','trial','p50_ms','p95_ms','p99_ms','successful_throughput','success','failed','server_counts']}
                    http(args.router+'/benchmark/scenario-results',payload)
                    write_partial(args.output,report,rows)
                    print('RESULT '+json.dumps({key:summary[key] for key in ['scenario','policy','trial','success','failed','p95_ms','p99_ms','successful_throughput','server_counts']}),flush=True)
        stats=http(args.agent+'/stats')
        assert stats['model_sha256']==frozen['model_sha256'] and stats['total_updates']==frozen['total_updates'] and stats['observations']==frozen['observations']
        report['final_agent_stats']=stats;report['aggregate']={}
        for scenario in dict.fromkeys(c['name'] for c in plan['scenarios']):
            report['aggregate'][scenario]={}
            for policy in policies:
                subset=[row for row in rows if row['scenario']==scenario and row['policy']==policy]
                runs=[run for run in report['runs'] if run['scenario']==scenario and run['policy']==policy]
                result=summarize(subset,sum(run['elapsed_seconds'] for run in runs))
                result['trial_p95_range_ms']=[min(run['p95_ms'] for run in runs),max(run['p95_ms'] for run in runs)]
                result['mean_trial_p95_ms']=statistics.mean(run['p95_ms'] for run in runs)
                result['mean_trial_throughput']=statistics.mean(run['successful_throughput'] for run in runs)
                result['phase_outcomes']={}
                for phase in ['steady','spike','recovery']:
                    phase_rows=[row for row in subset if row['phase']==phase]
                    result['phase_outcomes'][phase]={'offered':len(phase_rows),'success':sum(r['success'] for r in phase_rows),'p95_ms':percentile([r['latency_ms'] for r in phase_rows],.95)}
                report['aggregate'][scenario][policy]=result
        report['finished_utc']=datetime.now(timezone.utc).isoformat()
        print('AGGREGATE '+json.dumps(report['aggregate']),flush=True)
    finally:
        try:
            drain(args.router,args.backend_port_base)
            for worker,profile in enumerate(original_profiles,1):
                http(backend_url(worker,args.backend_port_base)+'/benchmark/profile',profile)
            http(args.agent+'/evaluation',{'enabled':before['evaluation_mode']})
            report['restored_profiles']=[http(backend_url(i,args.backend_port_base)+'/health')['profile'] for i in range(1,6)]
            report['original_profiles_restored']=report['restored_profiles']==original_profiles
            print('RESTORED '+str(report['original_profiles_restored']),flush=True)
        finally:write_partial(args.output,report,rows)
