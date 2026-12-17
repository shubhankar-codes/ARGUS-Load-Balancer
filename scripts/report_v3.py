"""Export an audited v3 comparison as CSV, Markdown and a publication-ready plot.

Plotting requires matplotlib; it is intentionally not a runtime dependency.
"""
import argparse
import csv
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
r = json.loads((args.output / 'conditions-results.json').read_text())
assert r['audit']['request_rows'] == 12312 and len(r['runs']) == 36
policies = r['plan']['policies']
names = dict(round_robin='Round robin', least_connections='Least connections',
             argus='ARGUS v3', telemetry_heuristic='Telemetry heuristic')
cases = dict(unequal_capacity='Unequal capacities', temporary_slowdown='Temporary slowdown',
             combined='Capacities + slowdown')
rows = []
for scenario in cases:
    for policy in policies:
        a = r['aggregate'][scenario][policy]
        rows.append(dict(scenario=scenario, policy=policy, requests=a['offered'],
                         success=a['success'], failed=a['failed'], failure_percent=a['failure_percent'],
                         pooled_p95_ms=a['p95_ms'], mean_trial_p95_ms=a['mean_trial_p95_ms'],
                         min_trial_p95_ms=a['trial_p95_range_ms'][0],
                         max_trial_p95_ms=a['trial_p95_range_ms'][1],
                         mean_trial_successful_rps=a['mean_trial_throughput'],
                         combined_successful_rps=a['successful_throughput'],
                         pooled_mean_ms=a['mean_ms'], pooled_p99_ms=a['p99_ms'],
                         max_dispatch_lag_ms=a['max_dispatch_lag_ms']))
with (args.output / 'conditions-summary.csv').open('w', newline='') as file:
    writer = csv.DictWriter(file, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)

lines = ['## Held-out HTTP results', '',
         'Three repeats of one locked unseen traffic/fault trace per condition; 36 trials and '
         '12,312 requests total. Each policy receives 3,078 requests. Latency includes '
         'failed requests and generator dispatch lag. Values below are **mean trial p95**, '
         'with the min–max of the three trial p95 values; pooled p95 is in the CSV.', '',
         '| Condition | Policy | Failures / requests | Mean trial p95, seconds (range) | Mean successful req/s |',
         '|---|---|---:|---:|---:|']
for row in rows:
    lines.append(f"| {cases[row['scenario']]} | {names[row['policy']]} | "
                 f"{row['failed']} / {row['requests']} | {row['mean_trial_p95_ms']/1000:.3f} "
                 f"({row['min_trial_p95_ms']/1000:.3f}–{row['max_trial_p95_ms']/1000:.3f}) | "
                 f"{row['mean_trial_successful_rps']:.3f} |")
lines += ['', '### Comparisons on these traces', '']
for scenario in cases:
    a = r['aggregate'][scenario]['argus']
    sentences = []
    for baseline in ['round_robin', 'least_connections', 'telemetry_heuristic']:
        b = r['aggregate'][scenario][baseline]
        change = 100 * (b['mean_trial_p95_ms'] - a['mean_trial_p95_ms']) / b['mean_trial_p95_ms']
        sentences.append(f"{abs(change):.1f}% {'lower' if change >= 0 else 'higher'} mean trial p95 "
                         f"than {names[baseline]} ({a['failed']} vs {b['failed']} failures)")
    lines.append(f"- **{cases[scenario]}:** ARGUS has " + '; '.join(sentences) + '.')
lines += ['', 'These observations concern unweighted RR/LC in a local HTTP delay testbed. '
          'The extra telemetry heuristic uses the same capacity/speed/backlog information '
          'without learning. Similar heuristic results mean a win over RR/LC does not '
          'establish that reinforcement learning is necessary. Weighted/adaptive production '
          'baselines, more independent traffic/fault seeds and real CPU/network workloads '
          'remain future validation. No statistical significance claim is made from three '
          'replays of each single trace.', '',
          'The earlier v2 workload differs, so old/new percentages are not a controlled '
          'ablation of the DQN change alone.', '',
          f"Model SHA-256: `{r['frozen_model']['model_sha256']}`. Frozen throughout measurement "
          f"at {r['frozen_model']['observations']:,} observations and "
          f"{r['frozen_model']['total_updates']:,} optimizer updates.", '',
          '### Audit', '', '```json', json.dumps(r['audit'], indent=2), '```', '']
(args.output / 'RESULTS.md').write_text('\n'.join(lines))

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
colors = ['#64748b', '#2563eb', '#0d9488', '#9333ea']
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
                     'axes.spines.top': False, 'axes.spines.right': False})
fig, axes = plt.subplots(2, 3, figsize=(12, 7), sharey='row')
labels = ['Round\nrobin', 'Least\nconnections', 'ARGUS\nv3', 'Telemetry\nheuristic']
failure_max = max(x['failure_percent'] for x in rows)
p95_max = max(x['max_trial_p95_ms']/1000 for x in rows)
for col, (scenario, title) in enumerate(cases.items()):
    subset = [x for x in rows if x['scenario'] == scenario]
    a, b = axes[0, col], axes[1, col]
    values = [x['mean_trial_p95_ms']/1000 for x in subset]
    a.bar(range(4), values, color=colors, width=.62)
    for pos, row in enumerate(subset):
        trials = [run['p95_ms']/1000 for run in r['runs']
                  if run['scenario'] == scenario and run['policy'] == row['policy']]
        a.scatter([pos-.07, pos, pos+.07], trials, s=22, color='white', edgecolor='#0f172a',
                  linewidth=.6, zorder=3)
        a.text(pos, max(trials)+.16, f'{values[pos]:.2f}', ha='center', fontsize=10)
    a.set_ylim(0, p95_max*1.2); a.set_title(title, fontweight='bold', pad=14)
    a.set_xticks(range(4), labels); a.grid(axis='y', alpha=.15); a.set_axisbelow(True)
    perc = [x['failure_percent'] for x in subset]
    b.bar(range(4), perc, color=colors, width=.62)
    for pos, row in enumerate(subset):
        b.text(pos, perc[pos]+failure_max*.025, f"{row['failed']}/{row['requests']}",
               ha='center', fontsize=9)
    b.set_ylim(0, max(1, failure_max*1.22)); b.yaxis.set_major_formatter(PercentFormatter())
    b.set_xticks(range(4), labels); b.grid(axis='y', alpha=.15); b.set_axisbelow(True)
axes[0, 0].set_ylabel('Mean trial p95 latency (seconds)')
axes[1, 0].set_ylabel('Failed requests (%)')
fig.suptitle('ARGUS v3 | Locked unseen HTTP traffic and fault schedules',
             x=.06, ha='left', fontsize=17, fontweight='bold')
fig.text(.06, .915, '4 policies · 3 conditions · 3 repeats · 12,312 requests · frozen checkpoint',
         color='#475569', fontsize=11)
fig.text(.06, .035,
         'Bars: mean trial p95; dots: individual trials. Failures remain in latency data.\n'
         'Same trace and server profiles within each condition. Telemetry heuristic has no learned parameters.\n'
         'Controlled service-delay containers; these results do not establish production or general RL superiority.',
         fontsize=9, color='#475569', linespacing=1.5)
fig.subplots_adjust(top=.83, bottom=.20, left=.07, right=.98, wspace=.15, hspace=.4)
fig.savefig(args.output / 'comparison.png', dpi=180, facecolor='white')
fig.savefig(args.output / 'comparison.pdf', facecolor='white')
plt.close(fig)
print(json.dumps({'summary_rows': len(rows), 'output': str(args.output)}))
