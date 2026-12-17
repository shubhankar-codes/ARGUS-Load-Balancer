"""Estimate immediate alternate-worker cost given the same prior dispatches."""
import argparse
import csv
import heapq
import json
import statistics
from pathlib import Path
from collections import defaultdict

root = Path(__file__).resolve().parents[3] / 'outputs'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--candidate', action='store_true', help='Replay the frozen v6 HTTP decisions')
candidate = parser.parse_args().candidate
source = root / ('override-v6' if candidate else 'unseen-v5')
results = json.loads((source/'conditions-results.json').read_text())
rows = list(csv.DictReader((source/'conditions-requests.csv').open()))
def key(row):
    return row['scenario'], int(row['trial']), int(row['index'])
heuristic = {key(row): row for row in rows if row['policy'] == 'telemetry_heuristic'}
decisions = []
for case in results['plan']['scenarios']:
    jobs = sorted((r for r in rows if r['policy']=='argus' and
                   key(r)[:2]==(case['name'],case['trial'])), key=lambda r:float(r['scheduled_s'])+float(r['dispatch_lag_ms'])/1000)
    slots = [[0.0]*c for c in case['workers']]
    for position,job in enumerate(jobs):
        work = float(job['work_ms'])
        chosen = int(job['server'])-1
        arrival = float(job['scheduled_s'])+float(job['dispatch_lag_ms'])/1000
        def finish(worker):
            start = max(arrival, slots[worker][0])
            factor = case['base_multipliers'][worker]
            for fault in case['slowdowns'].get(str(worker+1), []):
                if fault['start_s']<=start<fault['end_s']:
                    factor *= fault['multiplier']
            return start + work*factor/1000
        projected = finish(chosen)
        observed = (float(job['service_started_s'])+float(job['service_ms'])/1000
                    if job['service_started_s'] else projected)
        if job['argus_mode']=='learned':
            baseline = int(job['baseline_server'])-1
            alternate = finish(baseline)
            peer = heuristic[key(job)]
            target = next(iter(case['slowdowns']), None)
            fault_relation = 'neither worker'
            if target:
                target_worker = int(target) - 1
                if target_worker in (chosen, baseline):
                    fault = case['slowdowns'][target][0]
                    start = max(arrival, slots[target_worker][0])
                    timing = ('before' if start < fault['start_s'] else
                              'during' if start < fault['end_s'] else 'after')
                    role = 'chosen' if target_worker == chosen else 'baseline'
                    fault_relation = f'{role} target, {timing} slowdown'
            def branch(first):
                # Replay both forks from the same pre-request slots. Hold later
                # dispatch choices fixed to isolate queue propagation in this model.
                available = [queue.copy() for queue in slots]
                costs = []
                for offset, later in enumerate(jobs[position:]):
                    worker = first if offset == 0 else int(later['server'])-1
                    at = float(later['scheduled_s'])+float(later['dispatch_lag_ms'])/1000
                    start = max(at,heapq.heappop(available[worker]))
                    factor = case['base_multipliers'][worker]
                    for fault in case['slowdowns'].get(str(worker+1),[]):
                        if fault['start_s']<=start<fault['end_s']:
                            factor *= fault['multiplier']
                    end = start+float(later['work_ms'])*factor/1000
                    heapq.heappush(available[worker],end)
                    latency = min(5,end-at)
                    costs.append(latency+.15*latency**2+5*(end-at>5))
                return costs
            actual_branch, other_branch = branch(chosen),branch(baseline)
            decisions.append(dict(scenario=job['scenario'],trial=job['trial'],index=job['index'],
                phase=job['phase'],work_ms=work,chosen=chosen+1,baseline=baseline+1,
                fault_relation=fault_relation,actual_latency_ms=job['latency_ms'],
                estimated_chosen_ms=1000*(projected-arrival),
                estimated_alternate_ms=1000*(alternate-arrival),
                chosen_capacity=case['workers'][chosen],baseline_capacity=case['workers'][baseline],
                gain_lcb=job['gain_lcb'],actual_success=job['success'],
                predicted_chosen_penalty_ms=float(job['chosen_finish_ms'])-float(job['baseline_finish_ms']),
                immediate_cost_delta=actual_branch[0]-other_branch[0],
                remaining_trace_cost_delta=sum(actual_branch)-sum(other_branch),
                estimated_delta_ms=1000*(projected-alternate),
                chosen_reconstruction_error_ms=1000*(projected-observed) if job['service_started_s'] else '',
                cross_run_delta_ms=float(job['latency_ms'])-float(peer['latency_ms']),
                cross_run_same_baseline=int(peer['server'])==baseline+1))
        heapq.heapreplace(slots[chosen],observed)
assert len(decisions) == (79 if candidate else 422)
for r in decisions:
    r['estimated_immediate_outcome'] = ('faster' if r['estimated_delta_ms'] < -25 else
                                       'slower' if r['estimated_delta_ms'] > 25 else 'within 25 ms')
out=root/'override-v6'
out.mkdir(parents=True, exist_ok=True)
filename = '79-overrides.csv' if candidate else '422-overrides.csv'
with (out/filename).open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(decisions[0]));writer.writeheader();writer.writerows(decisions)
error=sorted(abs(r['chosen_reconstruction_error_ms']) for r in decisions if r['chosen_reconstruction_error_ms']!='')
threshold=25
def summarize(group):
    delta=[r['estimated_delta_ms'] for r in group]
    return dict(n=len(delta),faster=sum(d < -threshold for d in delta),slower=sum(d>threshold for d in delta),
                unresolved=sum(abs(d)<=threshold for d in delta),mean_delta_ms=statistics.mean(delta))
groups=defaultdict(list)
for row in decisions:
    groups[row['scenario']].append(row)
    groups['equal capacity' if row['chosen_capacity']==row['baseline_capacity'] else 'change capacity'].append(row)
    groups[row['phase']].append(row)
    groups[row['fault_relation']].append(row)
    score = float(row['gain_lcb'])
    groups['score under 0.05' if score < .05 else 'score 0.05 to under 0.10' if score < .1 else 'score 0.10 or above'].append(row)
report={'resolution_ms':threshold,'observed_successful_overrides':len(error),'chosen_abs_error_median_ms':statistics.median(error),'chosen_abs_error_p95_ms':error[int(.95*(len(error)-1))],'all':summarize(decisions),'groups':{k:summarize(v) for k,v in groups.items()}}
summary = 'diagnosis-v6.json' if candidate else 'diagnosis.json'
(out/summary).write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
