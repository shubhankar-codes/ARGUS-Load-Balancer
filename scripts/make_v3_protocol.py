"""Lock new HTTP test inputs before training. Contains no model evaluation."""
from pathlib import Path
import hashlib,json,random,math

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
root=Path(__file__).resolve().parents[1]
scenarios=[
 {'name':'unequal_capacity','seed':300001,'workers':[1,3,1,3,2],'base_multipliers':[1,.85,1.3,1.1,.95],'slowdowns':{}},
 {'name':'temporary_slowdown','seed':300002,'workers':[2]*5,'base_multipliers':[1]*5,'slowdowns':{'4':[{'start_s':11.3,'end_s':19.1,'multiplier':3.25}]}},
 {'name':'combined','seed':300003,'workers':[3,1,2,1,3],'base_multipliers':[1,.9,1.15,1.05,.95],'slowdowns':{'1':[{'start_s':9.6,'end_s':18.4,'multiplier':4.5}]}}]
for scenario in scenarios:
 rng=random.Random(scenario['seed']);trace=[]
 for phase,start,end,rate,work in [('steady',0,8,4.5,130),('spike',8,24,17.5,520),('recovery',24,32,5,160)]:
  at=start
  while True:
   at+=rng.expovariate(rate)
   if at>=end:break
   nominal=max(30,min(1100,int(rng.lognormvariate(math.log(work),.25))))
   trace.append({'at':at,'phase':phase,'work_ms':nominal})
 scenario['trace']=trace;scenario['trace_sha256']=digest(trace);scenario['duration_s']=32
plan={'version':'v3-unseen-1','repeats':3,'policies':['round_robin','least_connections','argus','telemetry_heuristic'],
      'training_seed_range':[100001,100200],'validation_seeds':list(range(200001,200007)),
      'live_training_seeds':list(range(400001,400005)),'test_seeds':[300001,300002,300003],
      'observation_times_s':[14.6,22.0],'scenarios':scenarios,
      'test_usage':'Files locked before model fitting; used once after validation checkpoint selection and live fine-tuning. No selection on HTTP test results.'}
path=root/'experiments/v3-unseen.json'
path.write_text(json.dumps(plan,indent=2)+'\n')
out=root.parents[1]/'outputs/retraining-v3';out.mkdir(exist_ok=True)
(out/'test-plan-locked.json').write_bytes(path.read_bytes())
(out/'split-manifest.json').write_text(json.dumps({'plan_sha256':digest(plan),'test_seeds':plan['test_seeds'],
    'training_seed_range':plan['training_seed_range'],'validation_seeds':plan['validation_seeds'],
    'live_training_seeds':plan['live_training_seeds'],'requests_per_test':{s['name']:len(s['trace']) for s in scenarios},
    'trace_hashes':{s['name']:s['trace_sha256'] for s in scenarios}},indent=2))
print('Locked test protocol:',digest(plan));print({s['name']:len(s['trace']) for s in scenarios})
