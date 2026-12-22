"""Verify matched request streams, measurements and the live dashboard."""
import csv
import hashlib
import itertools
import math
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
three_way = 'Telemetry' in report['summary']
policies = ['ARGUS','NGINX']
if three_way:
    policies.append('Telemetry')
    orders = list(itertools.permutations(policies))
else:
    orders = [policies, policies[::-1]]
assert len(traces) == len(orders)
assert [(t['trial'], t['policy']) for t in report['trials']] == [
    (i, policy) for i, order in enumerate(orders,1) for policy in order]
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
        if policy == 'Telemetry':
            assert all(r['mode'] in ('telemetry','fallback') for r in rows if r['outcome']=='ok')
        if policy == 'NGINX':
            assert not any(r['mode'] for r in rows)
        all_rows.extend(rows)
        t = next(t for t in report['trials'] if t['trial']==int(trial) and t['policy']==policy)
        assert t['samples'][0]['ready']==[1,2]
        assert all(s['agent'] for s in t['samples'])
        times = [float(r['latency_ms']) for r in rows]
        assert t['p95_ms']==statistics.quantiles(times,n=100,method='inclusive')[94]
        assert t['mean_ms']==statistics.mean(times)
        assert t['overrides']==sum(r['mode']=='learned' for r in rows)
        trials.append(dict(trial=trial,mean_ms=t['mean_ms'],overrides=t['overrides'],p95_ms=t['p95_ms'],failed=t['failed'],peak=t['peak_workers'],
                           ready_seconds=t['ready_seconds'],workers=Counter(r['worker'] for r in rows),
                           outcomes=Counter(r['outcome'] for r in rows)))
    value = report['summary'][policy]
    latencies = [float(x['latency_ms']) for x in all_rows]
    assert value['requests']==len(latencies)
    assert value['failed']==sum(x['outcome']!='ok' for x in all_rows)
    assert value['within_1s']==sum(x['outcome']=='ok' and float(x['latency_ms'])<=1000 for x in all_rows)
    assert value['p95_ms']==statistics.quantiles(latencies,n=100,method="inclusive")[94]
    assert value['mean_ms']==statistics.mean(latencies)
    assert value['overrides']==sum(x['mode']=='learned' for x in all_rows)
    assert value['max_lag_ms']==max(float(x['lag_ms']) for x in all_rows)
    audit[policy] = dict(**value,trials=trials,modes=Counter(x['mode'] for x in all_rows))
if '--live' in sys.argv:
    def get(port,route):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}"+route,timeout=5) as response:
            return json.load(response)
    health = get(18700,"/health")
    assert health['agent'] and health['ready']==[1,2]
    dashboard = get(13700,"/api/dashboards/uid/argus7" + ("dqn" if three_way else ""))['dashboard']
    assert get(13700,"/api/datasources/uid/argus7/health")['status']=='OK'
    targets = get(19790,'/api/v1/targets')['data']['activeTargets']
    assert len(targets)==2 and all(t['health']=='up' for t in targets)
    verified = 0
    for panel in dashboard['panels']:
        for query in panel.get('targets',[]):
            response = get(19790,"/api/v1/query?"+urllib.parse.urlencode(dict(query=query['expr'])))
            assert response['status']=='success'
            if three_way and query['expr'].startswith('vector('):
                metric = 'mean_ms' if 'mean_ms' in query['expr'] else 'p95_ms'
                gain = 100*(1-audit['ARGUS'][metric]/audit['Telemetry'][metric])
                assert math.isclose(float(response['data']['result'][0]['value'][1]),gain,abs_tol=1e-8)
                verified += 1
            if query['expr'].startswith(('exam_run{','exam_ablation{')):
                values = response['data']['result']
                assert len(values)==(1 if "policy=" in query["expr"] else len(policies))
                for row in values:
                    labels = row['metric']
                    assert float(row['value'][1])==audit[labels['policy']][labels['metric']]
                    verified += 1
    assert verified==(15 if three_way else 6)
    audit['monitoring']=dict(healthy_targets=2,verified_headlines=verified,panels=len(dashboard['panels']))
print(json.dumps(audit,indent=2))
(out/'audit.json').write_text(json.dumps(audit,indent=2))
