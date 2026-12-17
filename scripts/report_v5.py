"""Export an audited v5 comparison as CSV, Markdown and a publication-ready plot.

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
assert r['audit']['request_rows'] == 15088 and len(r['runs']) == 48
policies = r['plan']['policies']
names = dict(round_robin='Round robin', least_connections='Least connections',
             argus='ARGUS v5', telemetry_heuristic='Strengthened telemetry heuristic')
cases = dict(unequal_capacity='Unequal capacities', temporary_slowdown='Temporary slowdown',
             combined='Capacities + slowdown')
rows = []
for scenario in cases:
    for policy in policies:
        a = r['aggregate'][scenario][policy]
        rows.append(dict(scenario=scenario, policy=policy, requests=a['offered'],
                         success=a['success'], failed=a['failed'], failure_percent=a['failure_percent'], mean_cost=a['mean_cost'],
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
         'Four independent locked unseen traffic/fault traces per condition; 48 trials and '
         '15,088 requests total. Each policy receives 3,772 requests. Latency includes '
         'failed requests and generator dispatch lag. Values below are **mean case p95**, '
         'with the min–max of the four case p95 values; pooled p95 is in the CSV.', '',
         '| Condition | Policy | Failures / requests | Mean case p95, seconds (range) | Mean successful req/s | Mean cost |',
         '|---|---|---:|---:|---:|---:|']
for row in rows:
    lines.append(f"| {cases[row['scenario']]} | {names[row['policy']]} | "
                 f"{row['failed']} / {row['requests']} | {row['mean_trial_p95_ms']/1000:.3f} "
                 f"({row['min_trial_p95_ms']/1000:.3f}–{row['max_trial_p95_ms']/1000:.3f}) | "
                 f"{row['mean_trial_successful_rps']:.3f} | {row['mean_cost']:.4f} |")
lines += ['', '### Comparisons on these traces', '']
for scenario in cases:
    a = r['aggregate'][scenario]['argus']
    sentences = []
    for baseline in ['round_robin', 'least_connections', 'telemetry_heuristic']:
        b = r['aggregate'][scenario][baseline]
        change = 100 * (b['mean_trial_p95_ms'] - a['mean_trial_p95_ms']) / b['mean_trial_p95_ms']
        sentences.append(f"{abs(change):.1f}% {'lower' if change >= 0 else 'higher'} mean case p95 "
                         f"than {names[baseline]} ({a['failed']} vs {b['failed']} failures)")
    lines.append(f"- **{cases[scenario]}:** ARGUS has " + '; '.join(sentences) + '.')
lines += ['', 'These observations concern unweighted RR/LC in a local HTTP delay testbed. '
          'The extra telemetry heuristic uses the same capacity/speed/backlog information '
          'without learning. Similar heuristic results mean a win over RR/LC does not '
          'establish that reinforcement learning is necessary. Weighted/adaptive production '
          'baselines, more independent traffic/fault seeds and real CPU/network workloads '
          'remain future validation. Four independent traces per category are a small '
          'sample; the paired case analysis below reports uncertainty.', '',
          'The earlier v4 workload differs, so old/new percentages are not a controlled '
          'ablation of the DQN change alone.', '',
          f"Model SHA-256: `{r['frozen_model']['model_sha256']}`. Frozen throughout measurement "
          f"at {r['frozen_model']['observations']:,} observations and "
          f"{r['frozen_model']['total_updates']:,} optimizer updates.", '',
          '### Audit', '', '```json', json.dumps(r['audit'], indent=2), '```', '']
# The primary paired comparison keeps each independent trace as a sampling unit.
import random,statistics
pairs=[]
for case in r['plan']['scenarios']:
    runs={run['policy']:run for run in r['runs'] if run['scenario']==case['name'] and run['trial']==case['trial']}
    a,h=runs['argus'],runs['telemetry_heuristic']
    pairs.append(dict(case_id=case['case_id'],scenario=case['name'],seed=case['seed'],
                      argus_mean_cost=a['mean_cost'],heuristic_mean_cost=h['mean_cost'],
                      cost_difference=a['mean_cost']-h['mean_cost'],
                      argus_p95_ms=a['p95_ms'],heuristic_p95_ms=h['p95_ms'],
                      p95_difference_ms=a['p95_ms']-h['p95_ms'],argus_failures=a['failed'],heuristic_failures=h['failed']))
with (args.output/'paired-cases.csv').open('w',newline='') as file:
    writer=csv.DictWriter(file,fieldnames=list(pairs[0]));writer.writeheader();writer.writerows(pairs)
rng=random.Random(20261212);boot={key:[] for key in ['cost_difference','p95_difference_ms']}
for _ in range(10000):
    chosen=[]
    for scenario in cases:
        group=[p for p in pairs if p['scenario']==scenario]
        chosen.extend(rng.choices(group,k=4))
    for key in boot:boot[key].append(statistics.mean(p[key] for p in chosen))
paired={'unit':'independent paired traffic/fault case, stratified by category','cases':12,
        'cost_definition':'min(latency_s,5)+.15*min(latency_s,5)^2+5*failure',
        'bootstrap_replicates':10000,'bootstrap_seed':20261212,'differences_argus_minus_heuristic':{}}
for key,values in boot.items():
    values.sort();paired['differences_argus_minus_heuristic'][key]={'mean':statistics.mean(p[key] for p in pairs),
       'percentile_95_interval':[values[249],values[9749]],'cases_argus_lower':sum(p[key]<0 for p in pairs)}
(args.output/'paired-analysis.json').write_text(json.dumps(paired,indent=2))
lines += ['','### Primary paired comparison against the telemetry heuristic','',
          'The cost is latency in seconds plus 0.15 times squared latency, plus 5 for failure; latency is capped at the shared 5s proxy deadline for this training-aligned cost only. Ordinary latency metrics remain uncapped. Negative paired differences favor ARGUS. Case means are equally weighted; the aggregate CSV also reports request-weighted cost.','',
          '```json',json.dumps(paired,indent=2),'```','',
          'Bootstrap intervals describe these 12 cases in this testbed. Four traces per category are a small sample; infrastructure effects and new workload families remain untested. The model uses an explicit heuristic prior, a learned ensemble residual, disagreement/regret guards and eight-step counterfactual training. Both policies benefit from shared encoder fixes. Guard fallback and a mathematically equivalent single-action fast path are explicit; a no-override policy does not establish learning value. Gains establish incremental value for this hybrid on these cases, not the necessity of pure RL.','']
from collections import Counter
raw=list(csv.DictReader((args.output/'conditions-requests.csv').open()))
modes=Counter(row['argus_mode'] for row in raw if row['policy']=='argus')
lines += ['','### Actual learned participation','',
          f"ARGUS made {modes.get('learned',0)} learned overrides among {sum(modes.values())} requests. The other decisions used the explicit heuristic guard ({modes.get('heuristic_guard',0)}) or the mathematically equivalent unique-action fast path ({modes.get('heuristic_unique',0)}). Counts are independently reconciled to router counters; a learned override is an accepted prediction, not proof that each override helped.",'',
          'The ensemble score is mean predicted gain minus 1.5 times head disagreement, with threshold 0.02. It is a conservative heuristic, not a calibrated probabilistic confidence guarantee. The immediate-regret envelope bounds predicted finish (10% + 25ms), not true future latency.','']
(args.output/'interventions.json').write_text(json.dumps(dict(modes),indent=2))
(args.output / 'RESULTS.md').write_text('\n'.join(lines))

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
colors = ['#64748b', '#2563eb', '#0d9488', '#9333ea']
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
                     'axes.spines.top': False, 'axes.spines.right': False})
fig, axes = plt.subplots(2, 3, figsize=(12, 7), sharey='row')
labels = ['Round\nrobin', 'Least\nconnections', 'ARGUS\nv5', 'Telemetry\nheuristic']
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
        a.scatter([pos-.09, pos-.03, pos+.03, pos+.09], trials, s=22, color='white', edgecolor='#0f172a',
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
axes[0, 0].set_ylabel('Mean case p95 latency (seconds)')
axes[1, 0].set_ylabel('Failed requests (%)')
fig.suptitle('ARGUS v5 | New unseen traffic and fault schedules',
             x=.06, ha='left', fontsize=17, fontweight='bold')
fig.text(.06, .915, '4 policies · 12 independent cases · 15,088 requests · frozen checkpoint',
         color='#475569', fontsize=11)
fig.text(.06, .035,
         'Bars: mean case p95; dots: independent paired cases. Failures remain in latency data.\n'
         'Same trace and server profiles within each condition. Strengthened telemetry heuristic has no learned parameters.\n'
         'Controlled service-delay containers; these results do not establish production or general RL superiority.',
         fontsize=9, color='#475569', linespacing=1.5)
fig.subplots_adjust(top=.83, bottom=.20, left=.07, right=.98, wspace=.15, hspace=.4)
fig.savefig(args.output / 'comparison.png', dpi=180, facecolor='white')
fig.savefig(args.output / 'comparison.pdf', facecolor='white')
plt.close(fig)
fig, axes = plt.subplots(1, 2, figsize=(12, 6.8), sharey=True)
case_labels=[p['case_id'].replace('unequal_capacity','Capacity').replace('temporary_slowdown','Slowdown').replace('combined','Combined') for p in pairs]
pair_colors=[{'unequal_capacity':'#2563eb','temporary_slowdown':'#9333ea','combined':'#0d9488'}[p['scenario']] for p in pairs]
for ax,key,title in zip(axes,['cost_difference','p95_difference_ms'],['Mean cost difference','p95 latency difference (ms)']):
    ax.barh(range(len(pairs)),[p[key] for p in pairs],color=pair_colors,height=.65)
    ax.axvline(0,color='#0f172a',linewidth=1)
    ax.grid(axis='x',alpha=.15);ax.set_axisbelow(True);ax.set_title(title,fontweight='bold')
    ax.set_xlabel('ARGUS minus telemetry heuristic')
axes[0].set_yticks(range(len(pairs)),case_labels);axes[0].invert_yaxis()
fig.suptitle('ARGUS v5 versus telemetry heuristic | Every unseen paired case',x=.06,ha='left',fontsize=16,fontweight='bold')
fig.text(.06,.04,'Negative favors ARGUS; positive favors the telemetry heuristic. Each pair uses identical traffic and conditions.\n'
         'Mean cost = capped latency seconds + 0.15 × squared capped latency + 5 × failure. All cases are retained.',fontsize=9,color='#475569')
fig.subplots_adjust(top=.86,bottom=.17,left=.14,right=.97,wspace=.2)
fig.savefig(args.output/'paired-comparison.png',dpi=180,facecolor='white')
fig.savefig(args.output/'paired-comparison.pdf',facecolor='white');plt.close(fig)
print(json.dumps({'summary_rows': len(rows), 'output': str(args.output)}))
