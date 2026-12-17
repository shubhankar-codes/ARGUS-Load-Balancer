"""Audit a repeated benchmark against the preserved original trace and model invariants."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--original',type=Path,required=True)
parser.add_argument('--current',type=Path,required=True)
args=parser.parse_args()
old=json.loads((args.original/'benchmark-results.json').read_text())
report=json.loads((args.current/'benchmark-results.json').read_text())
rows=list(csv.DictReader((args.current/'benchmark-requests.csv').open()))
assert report['trace']==old['trace']
assert report['trace_sha256']==old['trace_sha256']
assert hashlib.sha256(json.dumps(report['trace'],sort_keys=True).encode()).hexdigest()==report['trace_sha256']
assert len(rows)==3150 and len(report['runs'])==9
assert report['final_agent_stats']['model_sha256']==report['frozen_model']['model_sha256']
assert report['final_agent_stats']['total_updates']==report['frozen_model']['total_updates']
assert report['final_agent_stats']['observations']==report['frozen_model']['observations']
groups=defaultdict(list)
for row in rows:groups[(row['policy'],int(row['trial']))].append(row)
assert len(groups)==9
for (policy,trial),group in groups.items():
    assert len(group)==350
    for index,(row,event) in enumerate(zip(sorted(group,key=lambda r:int(r['index'])),report['trace'])):
        assert int(row['index'])==index
        assert math.isclose(float(row['scheduled_s']),event['at'])
        assert int(row['work_ms'])==event['work_ms'] and row['phase']==event['phase']
        assert math.isclose(float(row['latency_ms']),float(row['wire_latency_ms'])+float(row['dispatch_lag_ms']),abs_tol=1e-5)
    summary=next(run for run in report['runs'] if run['trial']==trial and run['policy']==policy)
    successes=sum(row['success']=='True' for row in group)
    assert successes==summary['success'] and 350-successes==summary['failed']
phase_outcomes={}
for policy in report['aggregate']:
    phase_outcomes[policy]={}
    for phase in ['steady','spike','recovery']:
        group=[r for r in rows if r['policy']==policy and r['phase']==phase]
        successes=sum(row['success']=='True' for row in group)
        phase_outcomes[policy][phase]={'offered':len(group),'success':successes,'failed':len(group)-successes}
report['phase_outcomes']=phase_outcomes
report['audit']={'request_rows':len(rows),'nine_identical_replays_verified':True,
                 'same_trace_as_original_verified':True,'frozen_weights_and_counters_verified':True,
                 'client_latency_accounting_verified':True,
                 'max_dispatch_lag_ms':max(float(r['dispatch_lag_ms']) for r in rows)}
report['before_after']={'v1':old['aggregate'],'v2':report['aggregate'],
                       'note':'Both baselines rerun on v2 shared router. V2 changes architecture, reward, observations and training, so improvement is not attributable to training alone.'}
(args.current/'benchmark-results.json').write_text(json.dumps(report,indent=2))
print(json.dumps({'audit':report['audit'],'aggregate':report['aggregate'],'phases':phase_outcomes},indent=2))
