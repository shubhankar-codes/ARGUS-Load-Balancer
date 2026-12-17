"""Verify the running full stack: python3 scripts/smoke_test.py."""
import base64
import json
import os
import time
import urllib.request
import urllib.parse
from pathlib import Path

ports = {8010: int(os.getenv('ARGUS_ROUTER_PORT', '8010')),
         9000: int(os.getenv('ARGUS_AGENT_PORT', '9000')),
         9090: int(os.getenv('ARGUS_PROMETHEUS_PORT', '9090')),
         3000: int(os.getenv('ARGUS_GRAFANA_PORT', '3000'))}
ports.update({8000+i: int(os.getenv(f'ARGUS_SERVER{i}_PORT',str(8000+i))) for i in range(1,6)})
# Read the same port overrides as Compose without requiring python-dotenv.
for line in (Path(__file__).resolve().parents[1] / '.env').read_text().splitlines() if (Path(__file__).resolve().parents[1] / '.env').exists() else []:
    if '=' in line and not line.startswith('#'):
        key, value = line.split('=',1)
        if key not in os.environ:
            for standard, name in [(8010,'ARGUS_ROUTER_PORT'),(9000,'ARGUS_AGENT_PORT'),(9090,'ARGUS_PROMETHEUS_PORT'),(3000,'ARGUS_GRAFANA_PORT')]+[(8000+i,f'ARGUS_SERVER{i}_PORT') for i in range(1,6)]:
                if key == name:
                    ports[standard] = int(value)

def get(url, payload=None, auth=False):
    original_port = urllib.parse.urlparse(url).port
    url = url.replace(f'localhost:{original_port}', f'localhost:{ports[original_port]}')
    headers = {'Content-Type':'application/json'}
    if auth:
        headers['Authorization'] = 'Basic ' + base64.b64encode(b'admin:argus123').decode()
    data = json.dumps(payload).encode() if payload is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=30) as response:
        return json.load(response)

assert get('http://localhost:8010/health')['status'] == 'ok'
for i in range(1,6):
    assert get(f'http://localhost:{8000+i}/health')['server'] == str(i)
for i in range(10):
    result = get('http://localhost:8010/process', {'request_id':f'smoke-{i}', 'work_ms':10})
    assert result['status'] == 'ok', result
    assert result['server'] in list('12345'), result
assert get('http://localhost:9000/stats')['total_updates'] >= 10
for attempt in range(20):
    targets = get('http://localhost:9090/api/v1/targets')['data']['activeTargets']
    if len(targets) == 7 and all(t['health'] == 'up' for t in targets):
        break
    time.sleep(2)
else:
    raise AssertionError(targets)
assert get('http://localhost:3000/api/health')['database'] == 'ok'
assert get('http://localhost:3000/api/datasources/uid/argus-prometheus',auth=True)['url'] == 'http://prometheus:9090'
assert get('http://localhost:3000/api/dashboards/uid/argus-overview',auth=True)['dashboard']['title'] == 'ARGUS Overview'
print('PASS: five backends, routed requests, DQN training, seven Prometheus targets, Grafana data source and dashboard')
