"""Audit the v6 prospective HTTP comparison and report paired case differences."""
import csv
import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from statistics import mean, quantiles

out = Path(__file__).resolve().parents[3] / 'outputs/override-v6'
results = json.loads((out/'conditions-results.json').read_text())
plan = json.loads((out/'test-plan-locked.json').read_text())
train = json.loads((out/'training.json').read_text())
assert plan == results['plan'] and results['original_profiles_restored']
assert results['frozen_model']['model_sha256'] == results['final_agent_stats']['model_sha256'] == train['model_sha256']
assert results['final_agent_stats']['observations'] == train['observations']
assert results['final_agent_stats']['total_updates'] == train['updates']
assert not set(plan['test_seeds']).intersection(plan['additional_training_seeds'])
rows = list(csv.DictReader((out/'conditions-requests.csv').open()))
groups = {}
for row in rows:
    groups.setdefault((row['scenario'],int(row['trial']),row['policy']),[]).append(row)
assert len(groups) == len(results['runs']) == 48
cost = {}
p95 = {}
modes = Counter()
for case in plan['scenarios']:
    for policy in plan['policies']:
        key = case['name'],case['trial'],policy
        group = sorted(groups[key],key=lambda row:int(row['index']))
        assert len(group) == len(case['trace'])
        for i,(event,row) in enumerate(zip(case['trace'],group)):
            assert int(row['index'])==i and event['at']==float(row['scheduled_s']) and event['work_ms']==int(row['work_ms'])
            if policy=='argus':
                modes[row['argus_mode']] += 1
                if row['argus_mode']=='learned':
                    assert row['baseline_server']!=row['server'] and float(row['gain_lcb'])>=.04
                    assert float(row['chosen_finish_ms'])<=float(row['baseline_finish_ms'])+25.01
        latencies=[float(row['latency_ms']) for row in group]
        costs=[]
        for row,latency in zip(group,latencies):
            t=min(latency/1000,5)
            costs.append(t+.15*t*t+5*(row['success']!='True'))
        cost[key]=mean(costs)
        p95[key]=quantiles(latencies,n=100,method='inclusive')[94]
        run=next(x for x in results['runs'] if (x['scenario'],x['trial'],x['policy'])==key)
        assert abs(cost[key]-run['mean_cost'])<1e-8 and abs(p95[key]-run['p95_ms'])<1e-6
        assert len(run['observations'])==10 and all(x['verified'] for x in run['observations'])
        assert abs(run['wall_monotonic_delta_s'])<.25
summary={}
for policy in plan['policies']:
    subset=[k for k in groups if k[-1]==policy]
    summary[policy]=dict(cost=mean(cost[k] for k in subset),mean_case_p95_ms=mean(p95[k] for k in subset),
                         failures=sum(r['success']!='True' for k in subset for r in groups[k]),requests=sum(len(groups[k]) for k in subset))
pairs=[]
for case in plan['scenarios']:
    key=case['name'],case['trial']
    a=(*key,'argus')
    h=(*key,'telemetry_heuristic')
    pairs.append(dict(scenario=key[0],trial=key[1],cost_delta=cost[a]-cost[h],p95_delta_ms=p95[a]-p95[h]))
rng=random.Random(641)
interval={}
for field in ['cost_delta','p95_delta_ms']:
    categories=[[r[field] for r in pairs if r['scenario']==category] for category in sorted({r['scenario'] for r in pairs})]
    samples=sorted(mean(x for values in categories for x in rng.choices(values,k=len(values))) for _ in range(10000))
    interval[field]=[samples[249],samples[9749]]
record=dict(rows=len(rows),metrics=summary,paired_intervals=interval,paired_cases=pairs,decision_modes=modes,profiles_restored=True)
(out/'comparison.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record,indent=2))
