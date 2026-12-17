"""Audit the locked controlled-condition suite after all 27 runs complete."""
import argparse
from collections import Counter,defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--reference',type=Path,required=True)
args=parser.parse_args()
report=json.loads((args.output/'conditions-results.json').read_text())
reference=json.loads(args.reference.read_text())
plan=json.loads((args.output/'plan-frozen.json').read_text())
rows=list(csv.DictReader((args.output/'conditions-requests.csv').open()))
assert report['plan']==plan
assert hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()==report['plan_sha256']
assert report['trace']==reference['trace']
assert hashlib.sha256(json.dumps(report['trace'],sort_keys=True).encode()).hexdigest()==report['trace_sha256']==plan['trace_sha256']
assert report['frozen_model']['model_sha256']==reference['frozen_model']['model_sha256']==report['final_agent_stats']['model_sha256']
for key in ['total_updates','observations']:
    assert report['final_agent_stats'][key]==report['frozen_model'][key]
assert len(report['runs'])==27 and len(rows)==9450
assert report['original_profiles_restored'] and report['restored_profiles']==report['original_profiles']
conditions={condition['name']:condition for condition in plan['scenarios']}
groups=defaultdict(list)
for row in rows:groups[(row['scenario'],row['policy'],int(row['trial']))].append(row)
assert len(groups)==27
for key,group in groups.items():
    condition=conditions[key[0]]
    assert len(group)==350
    for index,(row,event) in enumerate(zip(sorted(group,key=lambda r:int(r['index'])),report['trace'])):
        assert int(row['index'])==index and row['phase']==event['phase']
        assert math.isclose(float(row['scheduled_s']),event['at']) and int(row['work_ms'])==event['work_ms']
        assert math.isclose(float(row['latency_ms']),float(row['wire_latency_ms'])+float(row['dispatch_lag_ms']),abs_tol=1e-5)
        if row['success']=='True':
            worker=int(row['server'])
            assert row['response_scenario']==key[0]
            assert int(row['worker_capacity'])==condition['workers'][worker-1]
            started=float(row['service_started_s']);expected=1.0
            for window in condition['slowdowns'].get(str(worker),[]):
                if window['start_s']<=started<window['end_s']:expected*=window['multiplier']
            assert float(row['service_factor'])==expected
            assert float(row['service_ms'])>=int(row['work_ms'])*expected-2
    run=next(run for run in report['runs'] if (run['scenario'],run['policy'],run['trial'])==key)
    assert run['condition_sha256']==hashlib.sha256(json.dumps(condition,sort_keys=True).encode()).hexdigest()
    successes=sum(row['success']=='True' for row in group)
    assert run['success']==successes and run['failed']==350-successes
    assert run['server_counts']==dict(Counter(row['server'] for row in group))
    lat=[float(row['latency_ms']) for row in group]
    quantiles=statistics.quantiles(lat,n=100,method='inclusive')
    for label,value in [('p50_ms',statistics.median(lat)),('p95_ms',quantiles[94]),('p99_ms',quantiles[98])]:
        assert math.isclose(run[label],value,abs_tol=1e-5)
    assert math.isclose(run['elapsed_seconds'],max(35,max(float(row['finished_s']) for row in group)))
    assert math.isclose(run['successful_throughput'],successes/run['elapsed_seconds'])
    assert len(run['acknowledgements'])==5 and len(run['observations'])==10
    for ack in run['acknowledgements']:
        worker=ack['worker'];profile=ack['profile']
        assert abs(ack['clock_skew_estimate_s'])<.25
        assert profile['workers']==condition['workers'][worker-1]
        assert profile['scenario']==key[0] and profile['epoch']==run['epoch']
        assert profile['slowdowns']==condition['slowdowns'].get(str(worker),[])
    for obs in run['observations']:
        assert obs['verified'] and abs(obs['relative_s']-obs['target_s'])<=1
        assert obs['health']['profile']['epoch']==run['epoch']
        worker=obs['worker'];expected=1.0
        for window in condition['slowdowns'].get(str(worker),[]):
            if window['start_s']<=obs['relative_s']<window['end_s']:expected*=window['multiplier']
        assert obs['health']['current_factor']==expected
        assert obs['health']['profile']['workers']==condition['workers'][worker-1]
    assert all(worker['waiting']==0 and worker['active']==0 for worker in run['post_trial_workers'])
    for worker in run['post_trial_workers']:
        assert 0<=worker['slowed_jobs']<=worker['started_jobs']
        if worker['server'] not in condition['slowdowns']:assert worker['slowed_jobs']==0
report['audit']={'request_rows':9450,'trial_groups':27,'identical_trace_verified':True,
                 'locked_condition_plan_verified':True,'server_clock_and_profile_acks_verified':135,
                 'runtime_capacity_and_factor_observations_verified':270,
                 'successful_response_capacity_and_service_factors_verified':True,
                 'percentiles_and_latency_accounting_verified':True,'frozen_model_verified':True,
                 'original_profiles_restored':True,
                 'max_dispatch_lag_ms':max(float(row['dispatch_lag_ms']) for row in rows)}
(args.output/'conditions-results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report['audit'],indent=2))
