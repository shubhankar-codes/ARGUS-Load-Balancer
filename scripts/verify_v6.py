"""Reconcile HTTP records with the isolated router and worker observations."""
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re

out = Path(__file__).resolve().parents[3] / 'outputs/override-v6'
verification = out / 'verification'


def read(path):
    return json.loads(path.read_text())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


results = read(out / 'conditions-results.json')
plan = read(out / 'test-plan-locked.json')
assert results['controller'] == 'docker-shared-clock'
assert results['plan_sha256'] == digest(plan)
assert plan == read(out / 'first-session/plan-frozen.json')
assert results['restored_profiles'] == results['original_profiles']
workers = read(verification / 'workers.json')
assert [w['profile'] for w in workers] == results['original_profiles']
assert all(w['waiting'] == w['active'] == 0 for w in workers)
agent = read(verification / 'agent.json')
for key in ['model_sha256', 'gate', 'total_updates', 'observations', 'branch_samples', 'evaluation_mode']:
    assert agent[key] == results['prior_agent_stats'][key] == results['final_agent_stats'][key]
assert agent['evaluation_mode']
cases = {(c['name'], c['trial']): c for c in plan['scenarios']}
assert len(cases) == len(set(plan['test_seeds'])) == 12
prior = read(out.parent / 'unseen-v5/conditions-results.json')['plan']
assert not set(plan['test_seeds']) & set(prior['test_seeds'] + plan['validation_seeds'] + plan['additional_training_seeds'])
assert not {c['trace_sha256'] for c in cases.values()} & {c['trace_sha256'] for c in prior['scenarios']}
for key, case in cases.items():
    assert case['trace_sha256'] == digest(case['trace'])
    order = [r['policy'] for r in results['runs'] if (r['scenario'], r['trial']) == key]
    offset = case['trial'] - 1
    assert order == plan['policies'][offset:] + plan['policies'][:offset]


def factor(case, worker, start):
    value = case['base_multipliers'][worker - 1]
    for fault in case['slowdowns'].get(str(worker), []):
        if fault['start_s'] <= start < fault['end_s']:
            value *= fault['multiplier']
    return value


for run in results['runs']:
    case = cases[run['scenario'], run['trial']]
    assert run['condition_sha256'] == digest(case)
    assert {a['worker'] for a in run['acknowledgements']} == set(range(1, 6))
    for ack in run['acknowledgements']:
        w = ack['worker']
        assert abs(ack['clock_skew_estimate_s']) < .25
        assert ack['profile'] == dict(scenario=case['name'], workers=case['workers'][w-1],
                                      base_multiplier=case['base_multipliers'][w-1], epoch=run['epoch'],
                                      slowdowns=case['slowdowns'].get(str(w), []))
    assert {(o['worker'], o['target_s']) for o in run['observations']} == {
        (w, t) for w in range(1, 6) for t in plan['observation_times_s']}
    for obs in run['observations']:
        assert abs(obs['relative_s'] - obs['target_s']) <= 1
        assert obs['health']['current_factor'] == factor(case, obs['worker'], obs['relative_s'])
    assert all(w['active'] == w['waiting'] == 0 for w in run['post_trial_workers'])

requests = Counter()
modes = Counter()
with (out / 'conditions-requests.csv').open() as stream:
    for row in csv.DictReader(stream):
        scenario = row['scenario']
        case = cases[scenario, int(row['trial'])]
        success = row['success'] == 'True'
        requests[scenario, row['policy'], row['server'], success] += 1
        if row['policy'] == 'argus':
            modes[scenario, row['argus_mode']] += 1
            assert (row['argus_mode'] == 'learned') == (row['server'] != row['baseline_server'])
        if success:
            w = int(row['server'])
            assert int(row['worker_capacity']) == case['workers'][w-1]
            assert math.isclose(float(row['service_factor']), factor(case, w, float(row['service_started_s'])))
        assert math.isclose(float(row['latency_ms']), float(row['dispatch_lag_ms']) + float(row['wire_latency_ms']), abs_tol=1e-5)

seen = Counter()
actual_modes = Counter()
for line in (verification / 'metrics.txt').read_text().splitlines():
    if line.startswith(('v5_scenario_requests_total{', 'v5_policy_interventions_total{')):
        labels = dict(re.findall(r'(\w+)="([^"]*)"', line))
        count = int(float(line.rsplit(' ', 1)[1]))
        if 'mode' in labels:
            actual_modes[labels['scenario'], labels['mode']] += count
        else:
            seen[labels['scenario'], labels['policy'], labels['server_id'], labels['outcome']=='success'] += count
assert requests == seen and modes == actual_modes
audit = dict(verified_router_requests=sum(seen.values()), verified_decisions=sum(actual_modes.values()),
             total_acknowledgements=sum(len(r['acknowledgements']) for r in results['runs']),
             verified_worker_samples=sum(len(r['observations']) for r in results['runs']),
             frozen_model=agent['model_sha256'], workers_restored_and_idle=True,
             max_dispatch_lag_ms=max(r['max_dispatch_lag_ms'] for r in results['runs']))
(verification / 'audit.json').write_text(json.dumps(audit, indent=2))
print(audit)
