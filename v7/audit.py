"""Verify matched request streams, measurements and the live dashboard."""
import csv
import hashlib
import json
import statistics
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

out = Path(sys.argv[1])
report = json.loads((out/'report.json').read_text())
raw = (out/'traces.json').read_bytes()
assert hashlib.sha256(raw).hexdigest()==report['trace_sha256']
traces = json.loads(raw)
assert report['restored']
policies = ['ARGUS','NGINX']
assert [t['policy'] for t in report['trials']]==['ARGUS','NGINX','NGINX','ARGUS']
audit = {}
for policy in policies:
    all_rows = []
    trials = []
    for trial,events in traces.items():
        with (out/f"{trial}-{policy}.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows)==len(events)==1728
        for index,(r,event) in enumerate(zip(rows,events)):
            assert r['policy']==policy and r['trial']==trial and int(r['index'])==index
            assert [float(r['scheduled_s']),r['phase'],r['roll']]==event
        all_rows.extend(rows)
        t = next(t for t in report['trials'] if t['trial']==int(trial) and t['policy']==policy)
        assert t['samples'][0]['ready']==[1,2]
        assert all(s['agent'] for s in t['samples'])
        trials.append(dict(trial=trial,p95_ms=t['p95_ms'],failed=t['failed'],peak=t['peak_workers'],
                           ready_seconds=t['ready_seconds'],workers=Counter(r['worker'] for r in rows),
                           outcomes=Counter(r['outcome'] for r in rows)))
    value = report['summary'][policy]
    latencies = [float(x['latency_ms']) for x in all_rows]
    assert value['requests']==len(latencies)
    assert value['failed']==sum(x['outcome']!='ok' for x in all_rows)
    assert value['within_1s']==sum(x['outcome']=='ok' and float(x['latency_ms'])<=1000 for x in all_rows)
    assert value['p95_ms']==statistics.quantiles(latencies,n=100,method="inclusive")[94]
    audit[policy] = dict(**value,trials=trials,modes=Counter(x['mode'] for x in all_rows))
if '--live' in sys.argv:
    def get(port,route):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}"+route,timeout=5) as response:
            return json.load(response)
    health = get(18700,"/health")
    assert health['agent'] and health['ready']==[1,2]
    dashboard = get(13700,"/api/dashboards/uid/argus7")['dashboard']
    assert get(13700,"/api/datasources/uid/argus7/health")['status']=='OK'
    targets = get(19790,'/api/v1/targets')['data']['activeTargets']
    assert len(targets)==2 and all(t['health']=='up' for t in targets)
    verified = 0
    for panel in dashboard['panels']:
        for query in panel.get('targets',[]):
            response = get(19790,"/api/v1/query?"+urllib.parse.urlencode(dict(query=query['expr'])))
            assert response['status']=='success'
            if query['expr'].startswith('exam_run{'):
                values = response['data']['result']
                assert len(values)==2
                for row in values:
                    labels = row['metric']
                    assert float(row['value'][1])==audit[labels['policy']][labels['metric']]
                    verified += 1
    assert verified==6
    audit['monitoring']=dict(healthy_targets=2,verified_headlines=verified,panels=len(dashboard['panels']))
print(json.dumps(audit,indent=2))
(out/'audit.json').write_text(json.dumps(audit,indent=2))
