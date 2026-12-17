"""Independent audit of locked unseen v5 traffic and faults, including all four policies."""
import argparse,csv,hashlib,json,math,statistics
from collections import Counter,defaultdict
from pathlib import Path
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--training',type=Path,required=True)
args=parser.parse_args()
r=json.loads((args.output/'conditions-results.json').read_text())
locked=json.loads((args.training/'test-plan-locked.json').read_text())
manifest=json.loads((args.training/'split-manifest.json').read_text())
live=json.loads((args.training/'training-final.json').read_text())
assert r['plan']==locked and r['plan_sha256']==manifest['plan_sha256']==hashlib.sha256(json.dumps(locked,sort_keys=True).encode()).hexdigest()
assert not set(locked['test_seeds']) & set(locked['validation_seeds'])
assert len(set(locked['test_seeds']))==12
assert not set(locked['test_seeds']) & set(manifest['calibration_seeds'])
assert not r['development_only']
assert r['controller']=='docker-shared-clock'
assert r['final_agent_stats']['gate']==r['prior_agent_stats']['gate']
assert all(not locked['training_seed_range'][0]<=seed<=locked['training_seed_range'][1] for seed in locked['test_seeds'])
assert r['frozen_model']['model_sha256']==live['frozen']['model_sha256']==r['final_agent_stats']['model_sha256']
for key in ['observations','total_updates']:assert r['final_agent_stats'][key]==r['frozen_model'][key]
rows=list(csv.DictReader((args.output/'conditions-requests.csv').open()))
expected=len(locked['policies'])*locked['repeats']*sum(len(case['trace']) for case in locked['scenarios'])
assert len(rows)==expected==manifest['expected_requests'] and len(r['runs'])==48
assert r['original_profiles_restored'] and r['restored_profiles']==r['original_profiles']
cases={(case['name'],case['trial']):case for case in locked['scenarios']};groups=defaultdict(list)
for row in rows:groups[(row['scenario'],row['policy'],int(row['trial']))].append(row)
assert len(groups)==48
interventions=Counter()
for (scenario,policy,trial),group in groups.items():
 case=cases[(scenario,trial)];trace=case['trace'];assert len(group)==len(trace)
 assert hashlib.sha256(json.dumps(trace,sort_keys=True).encode()).hexdigest()==case['trace_sha256']
 for index,(row,event) in enumerate(zip(sorted(group,key=lambda x:int(x['index'])),trace)):
  assert int(row['index'])==index and row['phase']==event['phase'] and int(row['work_ms'])==event['work_ms']
  assert math.isclose(float(row['scheduled_s']),event['at'])
  assert math.isclose(float(row['latency_ms']),float(row['wire_latency_ms'])+float(row['dispatch_lag_ms']),abs_tol=1e-5)
  if policy=='argus':
   mode=row['argus_mode'];assert mode in ['learned','heuristic_guard','heuristic_unique']
   interventions[mode]+=1
   baseline=int(row['baseline_server']);assert 1<=baseline<=5
   if mode=='learned':
    assert int(row['server'])!=baseline
    assert float(row['gain_lcb'])>r['prior_agent_stats']['gate']['margin']
    assert float(row['chosen_finish_ms'])<=float(row['baseline_finish_ms'])*(1+r['prior_agent_stats']['gate']['regret_fraction'])+25+.001
   else:assert int(row['server'])==baseline

  if row['success']=='True':
   worker=int(row['server']);started=float(row['service_started_s']);factor=case['base_multipliers'][worker-1]
   assert row['response_scenario']==scenario and int(row['worker_capacity'])==case['workers'][worker-1]
   for fault in case['slowdowns'].get(str(worker),[]):
    if fault['start_s']<=started<fault['end_s']:factor*=fault['multiplier']
   assert math.isclose(float(row['service_factor']),factor)
   assert float(row['service_ms'])>=int(row['work_ms'])*factor-2
 run=next(x for x in r['runs'] if (x['scenario'],x['policy'],x['trial'])==(scenario,policy,trial))
 assert abs(run['wall_monotonic_delta_s'])<.25
 assert run['condition_sha256']==hashlib.sha256(json.dumps(case,sort_keys=True).encode()).hexdigest()
 ok=sum(row['success']=='True' for row in group)
 assert run['success']==ok and run['failed']==len(trace)-ok
 assert run['server_counts']==dict(Counter(row['server'] for row in group))
 quantiles=statistics.quantiles([float(row['latency_ms']) for row in group],n=100,method='inclusive')
 assert math.isclose(run['p95_ms'],quantiles[94],abs_tol=1e-5) and math.isclose(run['p99_ms'],quantiles[98],abs_tol=1e-5)
 assert math.isclose(run['elapsed_seconds'],max(case['duration_s'],max(float(row['finished_s']) for row in group)))
 assert math.isclose(run['successful_throughput'],ok/run['elapsed_seconds'])
 cost=statistics.mean(min(5000,max(0,float(row['latency_ms'])))/1000+.15*(min(5000,max(0,float(row['latency_ms'])))/1000)**2+(0 if row['success']=='True' else 5) for row in group)
 assert math.isclose(run['mean_cost'],cost,abs_tol=1e-9)
 assert len(run['acknowledgements'])==5 and len(run['observations'])==10
 for ack in run['acknowledgements']:
  worker=ack['worker'];p=ack['profile']
  assert p['workers']==case['workers'][worker-1] and p['base_multiplier']==case['base_multipliers'][worker-1]
  assert p['epoch']==run['epoch'] and p['slowdowns']==case['slowdowns'].get(str(worker),[])
  assert abs(ack['clock_skew_estimate_s'])<.25
 for obs in run['observations']:
  worker=obs['worker'];h=obs['health'];factor=case['base_multipliers'][worker-1]
  for fault in case['slowdowns'].get(str(worker),[]):
   if fault['start_s']<=obs['relative_s']<fault['end_s']:factor*=fault['multiplier']
  assert obs['verified'] and abs(obs['relative_s']-obs['target_s'])<=1 and h['current_factor']==factor
  assert h['profile']['workers']==case['workers'][worker-1]
  measured=h['observation']
  assert not set(measured) & {'slowdowns','scenario','current_factor','epoch','base_multiplier'}
  assert 'active' in measured and 'queued_work_ms' in measured
  for job in measured['active']:
   assert set(job)=={'work_ms','elapsed_ms'} and job['work_ms']>=0 and job['elapsed_ms']>=0
 assert all(h['waiting']==0 and h['active']==0 for h in run['post_trial_workers'])
for case in locked['scenarios']:
 actual=[x['policy'] for x in r['runs'] if x['scenario']==case['name'] and x['trial']==case['trial']]
 rotation=(case['trial']-1)%4
 assert actual==locked['policies'][rotation:]+locked['policies'][:rotation]
 assert all(x['seed']==case['seed'] and x['case_id']==case['case_id'] for x in r['runs'] if x['scenario']==case['name'] and x['trial']==case['trial'])
r['audit']={'request_rows':expected,'trial_groups':48,'independent_cases':12,'locked_test_plan_and_trace_verified':True,
            'seed_namespaces_disjoint':True,'profile_acks_verified':240,'runtime_capacity_factor_checks_verified':480,
            'successful_response_metadata_verified':True,'quantile_and_latency_accounting_verified':True,
            'frozen_model_and_counters_verified':True,'original_profiles_restored':True,
            'no_future_fault_fields_in_observations':True,'primary_mean_cost_recomputed':True,'bounded_clock_probes_and_trial_pause_checks_verified':True,'policy_order_verified':True,'guarded_and_learned_routes_verified':dict(interventions),'progress_observations_no_oracle':True,
            'max_dispatch_lag_ms':max(float(row['dispatch_lag_ms']) for row in rows)}
(args.output/'conditions-results.json').write_text(json.dumps(r,indent=2))
print(json.dumps(r['audit'],indent=2))
