"""Make a presentation snapshot from the verified run."""
from pathlib import Path
import json
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

out = Path(sys.argv[1])
audit = json.loads((out/'final/audit.json').read_text())
report = json.loads((out/'final/report.json').read_text())
first = json.loads((out/'initial/report.json').read_text())
assert first["trace_sha256"] == report["trace_sha256"]
fig = plt.figure(figsize=(12,8),facecolor="white")
ink = "#16334a"
colors = {"ARGUS":"#08796b","NGINX":"#405aa8"}
plt.rcParams.update({"font.size":11,"text.color":ink,"axes.labelcolor":ink,"ytick.color":ink,"xtick.color":ink,
                     "axes.spines.right":False,"axes.spines.top":False,"axes.spines.left":False})
fig.text(.06,.926,"ARGUS v7    /    DATABASE-BACKED EXAM PORTAL",color=colors['ARGUS'],weight='bold')
fig.text(.06,.848,"How did the portal handle a results rush?",fontsize=23,weight="bold")
fig.text(.06,.797,"Two matched schedules per route   •   3,456 lookups each   •   12 → 135 → 12 requests per second")
positions=[.06,.29,.47,.64,.81]
for x,t in zip(positions,['Policy','Client p95','Mean latency','Within 1 s','Failed']):
    fig.text(x,.713,t,weight='bold')
for i,name in enumerate(colors):
    row=audit[name]
    for x,t in zip(positions,[name if i==0 else 'NGINX least_conn',f"{row['p95_ms']:,.0f} ms",f"{row['mean_ms']:,.0f} ms",
                              f"{100*row['within_1s']/row['requests']:.1f}%",str(row['failed'])]):
        fig.text(x,.658-i*.055,t,fontsize=13,color=colors[name],weight='bold')
fig.text(.06,.512,"Ready application workers during each trial",fontsize=15,weight='bold')
for j in [1,2]:
    ax=fig.add_axes([.08+(j-1)*.46,.235,.39,.205])
    ax.axvspan(4,16,color='#f6ead2')
    for trial in report['trials']:
        if trial['trial']!=j:continue
        samples=trial['samples']
        ax.step([s['at'] for s in samples],[len(s['ready']) for s in samples],where="post",color=colors[trial['policy']],
                lw=2.5,ls='-' if trial['policy']=='ARGUS' else '--',label=trial['policy'])
    ax.set_xlim(0,22)
    ax.set_ylim(0,5.5)
    ax.set_yticks([0,2,3,4,5])
    ax.set_xlabel(f"Pair {j}  ·  Elapsed seconds")
    ax.grid(axis='y',alpha=.25)
    ax.legend(loc='lower right',ncol=2,fontsize=9,frameon=False)
fig.text(.06,.12,"The shaded region marks the 12-second burst. Both policies share the same CPU and queue autoscaler and PostgreSQL records.",fontsize=10)
fig.text(.06,.081,f"ARGUS used {audit['ARGUS']['overrides']} learned overrides recorded in successful responses. The other routing decisions use telemetry or fallback rules.",fontsize=10)
fig.text(.06,.042,"Local Docker experiment with synthetic students. The two pairs describe this workload. Failed attempts are included in the latency figures.",fontsize=10)
fig.savefig(out/'exam-comparison.pdf')
fig.savefig(out/'exam-comparison.png',dpi=105)
