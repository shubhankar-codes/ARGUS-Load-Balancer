"""V3 live fine-tuning on separate randomized seeds; never reads held-out files."""
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,hashlib,json,math,random,time,urllib.request
from pathlib import Path

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
ROUTER='http://localhost:18010';AGENT='http://localhost:19000'
def http(url,payload=None):
 req=urllib.request.Request(url,data=json.dumps(payload).encode() if payload is not None else None,headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=15) as response:return json.load(response)
def wait_idle():
 deadline=time.monotonic()+150
 while time.monotonic()<deadline:
  workers=[http(f'http://localhost:{18000+i}/health') for i in range(1,6)]
  state=http(ROUTER+'/health')
  if not any(w['active'] or w['waiting'] for w in workers) and not any(state['inflight']) and state['training_queue']==0:return
  time.sleep(.5)
 raise RuntimeError('Live training did not drain')
def send(i,work_ms):
 try:
  result=http(ROUTER+'/process?policy=argus&learn=true&scenario=demo',{'request_id':f'v3-train-{i}','work_ms':work_ms})
  return {'success':result['status']=='ok','server':result['server'],'work_ms':work_ms}
 except Exception as exc:return {'success':False,'error':repr(exc),'work_ms':work_ms}
original=[http(f'http://localhost:{18000+i}/health')['profile'] for i in range(1,6)]
before=http(AGENT+'/stats');assert before['schema']=='argus-v3-cost-40'
http(AGENT+'/evaluation',{'enabled':False})
report={'before':before,'episodes':[],'training_seeds':[400001,400002,400003,400004],
        'method':'Real HTTP fine-tuning with independently randomized capacity/speed/fault profiles, separate seed namespace; no held-out test files read.'}
started=time.monotonic();total=0
try:
 for seed in report['training_seeds']:
  wait_idle();rng=random.Random(seed)
  capacities=[rng.randint(1,4) for _ in range(5)]
  if sum(capacities)<8:capacities[0]+=8-sum(capacities)
  bases=[rng.uniform(.75,1.4) for _ in range(5)]
  trace=[];at=0.0
  for i in range(300):
   if i%75==0:rate=rng.choice([6,10,15,19]);base=rng.choice([120,250,450,650])
   at+=rng.expovariate(rate)
   trace.append({'at':at,'work_ms':max(30,min(1100,int(rng.lognormvariate(math.log(base),.3))))})
  target=rng.randrange(5);low=at*rng.uniform(.2,.35);high=low+min(8,at*.25);multiplier=rng.uniform(2,4.5)
  epoch=time.time()+2;profiles=[]
  for worker in range(5):
   profile={'scenario':'demo','workers':capacities[worker],'base_multiplier':bases[worker],
            'epoch':epoch,'slowdowns':[{'start_s':low,'end_s':high,'multiplier':multiplier}] if worker==target else []}
   ack=http(f'http://localhost:{18001+worker}/benchmark/profile',profile);assert ack['profile']==profile;profiles.append(profile)
  print(f'LIVE_TRAIN seed={seed} capacities={capacities} requests=300 seconds={at:.1f}',flush=True)
  origin=time.monotonic()+(epoch-time.time())
  with ThreadPoolExecutor(max_workers=128) as pool:
   futures=[]
   for i,event in enumerate(trace):
    remaining=origin+event['at']-time.monotonic()
    if remaining>0:time.sleep(remaining)
    futures.append(pool.submit(send,total+i,event['work_ms']))
   rows=[future.result() for future in as_completed(futures)]
  total+=300;wait_idle()
  stats=http(AGENT+'/stats')
  deadline=time.monotonic()+30
  while stats['observations']<before['observations']+total and time.monotonic()<deadline:
   time.sleep(.2);stats=http(AGENT+'/stats')
  assert stats['observations']==before['observations']+total
  episode={'seed':seed,'profiles':profiles,'trace':trace,'rows':rows,'success':sum(r['success'] for r in rows),'after_stats':stats}
  report['episodes'].append(episode)
  print('LIVE_RESULT '+json.dumps({'seed':seed,'success':episode['success'],'failed':300-episode['success'],'observations':stats['observations'],'updates':stats['total_updates']}),flush=True)
finally:
 wait_idle()
 for i,profile in enumerate(original,1):http(f'http://localhost:{18000+i}/benchmark/profile',profile)
 frozen=http(AGENT+'/evaluation',{'enabled':True})
 report.update({'after':http(AGENT+'/stats'),'frozen':frozen,'elapsed_seconds':time.monotonic()-started,
                'requests':total,'original_profiles_restored':True})
 (args.output/'live-finetuning.json').write_text(json.dumps(report,indent=2))
print('LIVE_FINE_TUNING_COMPLETE '+json.dumps({'requests':total,'seconds':report['elapsed_seconds'],'frozen':report['frozen']}),flush=True)
