"""Pre-register fresh paired test traffic and faults, without running any policy."""
import hashlib,json,math,random
from pathlib import Path
root=Path(__file__).resolve().parents[1]
out=root.parents[1]/'outputs/retraining-v5';out.mkdir(exist_ok=True)
path=root/'experiments/v5-unseen.json'
assert not path.exists() and not (out/'test-plan-locked.json').exists()
digest=lambda value:hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
cases=[]
for category_index,name in enumerate(['unequal_capacity','temporary_slowdown','combined']):
 for trial in range(1,5):
  seed=930000+category_index*100+trial;rng=random.Random(seed)
  slots=[1,1,2,3,3];rng.shuffle(slots)
  bases=[round(rng.uniform(.75,1.3),3) for _ in range(5)]
  if name=='temporary_slowdown':slots=[2]*5;bases=[1.0]*5
  faults={}
  if name!='unequal_capacity':
   worker=rng.randrange(5);start=round(rng.uniform(7,10),3);end=round(rng.uniform(15,18),3)
   faults[str(worker+1)]=[{'start_s':start,'end_s':end,'multiplier':round(rng.uniform(2.5,4.5),3)}]
  trace=[]
  for phase,start,end,rate in [('steady',0,5,rng.uniform(4,6)),('spike',5,19,rng.uniform(16,21)),('recovery',19,24,rng.uniform(4,6))]:
   at=start
   while True:
    at+=rng.expovariate(rate)
    if at>=end:break
    if phase=='spike':base=rng.choices([80,350,1000],[.3,.3,.4])[0]
    else:base=rng.choices([80,250,700],[.6,.3,.1])[0]
    work=max(25,min(1400,int(rng.lognormvariate(math.log(base),.25))))
    trace.append({'at':at,'phase':phase,'work_ms':work})
  cases.append({'name':name,'trial':trial,'case_id':f'{name}-{trial}','seed':seed,'workers':slots,
                'base_multipliers':bases,'slowdowns':faults,'duration_s':24,'trace':trace,'trace_sha256':digest(trace)})
plan={'version':'v5-unseen-1','policies':['round_robin','least_connections','argus','telemetry_heuristic'],
      'training_seed_range':[810001,810080],'validation_seeds':list(range(850001,850013)),
      'test_seeds':[c['seed'] for c in cases],'observation_times_s':[12,21],
      'scenarios':cases,'repeats':1,'traces_per_category':4,
      'selection_rule':'Minimum mean validation tail-sensitive cost, fixed 40000-decision budget plus separate real-HTTP validation; HTTP calibration on separate 880xxx seeds only; no HTTP test selection.',
      'primary_comparison':'ARGUS versus strengthened same-telemetry FCFS heuristic: paired per-trace mean cost and p95; also failures/mean/p99/throughput versus RR and LC.',
      'test_usage':'Locked before v5 fitting. Four independent traffic/fault seeds per category; complete four-position order rotation. No tuning after test measurement.'}
plan['calibration_seeds']=list(range(880001,880007))
plan['representation']='measured active-job progress, FIFO queued work and causal arrival history shared by learned and heuristic policies; no fault oracle'
plan['learning']='8-step counterfactual Double DQN, bootstrapped ensemble, baseline-anchored action contrasts, uncertainty and immediate-regret envelope'
path.write_text(json.dumps(plan,indent=2)+'\n');(out/'test-plan-locked.json').write_bytes(path.read_bytes())
(out/'split-manifest.json').write_text(json.dumps({'plan_sha256':digest(plan),'training_seed_range':plan['training_seed_range'],
 'validation_seeds':plan['validation_seeds'],'test_seeds':plan['test_seeds'],'expected_trials':48,
 'expected_requests':4*sum(len(c['trace']) for c in cases),'trace_hashes':{c['case_id']:c['trace_sha256'] for c in cases}},indent=2))
print(json.dumps({'plan_sha256':digest(plan),'cases':len(cases),'requests':4*sum(len(c['trace']) for c in cases)}))
