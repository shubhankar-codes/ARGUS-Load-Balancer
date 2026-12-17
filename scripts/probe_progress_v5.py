"""Controlled HTTP mechanism probe; demo namespace, never final evaluation traffic."""
from concurrent.futures import ThreadPoolExecutor
import json,time,urllib.request,zipfile,types
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import common
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT.parents[1]/'outputs/retraining-v5'
def http(path,payload=None):
 req=urllib.request.Request('http://localhost:18001'+path,data=json.dumps(payload).encode() if payload is not None else None,headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=15) as response:return json.load(response)
with zipfile.ZipFile(ROOT.parents[1]/'outputs/ARGUS-v4-unseen-bundle.zip') as z:old=z.read('ARGUS-v4/work/ARGUS-Load-Balancer/common.py').decode()
legacy=types.ModuleType('legacy');exec(compile(old,'archived-v4-common.py','exec'),legacy.__dict__)
original=http('/health')['profile'];assert not http('/health')['active'] and not http('/health')['waiting']
result={}
try:
 http('/benchmark/profile',{'scenario':'demo','workers':1,'base_multiplier':1,'epoch':0,'slowdowns':[]})
 with ThreadPoolExecutor(max_workers=1) as pool:
  first=pool.submit(http,'/process',{'request_id':'progress-probe-first','work_ms':1000})
  deadline=time.monotonic()+2;sample=None
  while time.monotonic()<deadline:
   h=http('/health');obs=h['observation']
   if obs.get('active') and obs['active'][0]['elapsed_ms']>=700:sample=h;break
   time.sleep(.015)
  assert sample is not None,'Did not capture the requested active-progress interval'
  obs=sample['observation'];now=sample['server_now']
  _,old_est=legacy.encode_worker(obs,[],200,now);_,new_est=common.encode_worker(obs,[],200,now)
  begun=time.monotonic();second=http('/process',{'request_id':'progress-probe-second','work_ms':200});actual=(time.monotonic()-begun)*1000
  first.result()
  result={'purpose':'Isolated same-observation prediction mechanism probe, not a held-out routing performance claim',
    'observation':obs,'old_predicted_finish_ms':old_est['heuristic_cost_ms'],'new_predicted_finish_ms':new_est['heuristic_cost_ms'],
    'actual_client_latency_ms':actual,'old_absolute_error_ms':abs(old_est['heuristic_cost_ms']-actual),
    'new_absolute_error_ms':abs(new_est['heuristic_cost_ms']-actual),'request_success':second['status']=='ok'}
finally:
 deadline=time.monotonic()+5
 while time.monotonic()<deadline:
  h=http('/health')
  if not h['active'] and not h['waiting']:break
  time.sleep(.05)
 http('/benchmark/profile',original)
 result['original_profile_restored']=http('/health')['profile']==original
 (OUT/'http-progress-probe.json').write_text(json.dumps(result,indent=2))
print(json.dumps({k:v for k,v in result.items() if k!='observation'},indent=2))
