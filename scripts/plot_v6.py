"""Build the two-page viva handout from audited HTTP data and paired simulations."""
import csv
import json
import statistics
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle

out = Path(__file__).resolve().parents[3] / "outputs/override-v6"
data = json.loads((out/"comparison.json").read_text())
diagnosis = json.loads((out/"diagnosis.json").read_text())
assert json.loads((out/"verification/audit.json").read_text())["verified_router_requests"] == data["rows"]
ink, slate, green, blue, orange = "#142b42", "#4c6174", "#007567", "#3659a3", "#ad4921"
plt.rcParams.update({"font.family":"DejaVu Sans", "text.color":ink, "axes.labelcolor":slate,
                     "xtick.color":slate, "ytick.color":ink, "axes.spines.top":False,
                     "axes.spines.right":False, "axes.spines.left":False, "axes.spines.bottom":False})


def page(title, subtitle, section):
    fig = plt.figure(figsize=(12,8.5),facecolor="white")
    fig.text(.055,.937,"ARGUS    /    "+section,fontsize=11,color=green,weight="bold")
    fig.text(.055,.865,title,fontsize=23,weight="bold")
    fig.text(.055,.817,subtitle,fontsize=12,color=slate)
    return fig


def table(fig, top, headers, rows):
    positions = [.065,.46,.63,.81]
    for i, row in enumerate([headers]+rows):
        y = top-i*.048
        if i in (0,3):
            fig.add_artist(Rectangle((.055,y-.012),.89,.046,transform=fig.transFigure,
                                     facecolor="#e5f5f0" if i else "#e9eff5",zorder=0))
        for x, text in zip(positions,row):
            fig.text(x,y,text,fontsize=11.5,weight="bold" if i in (0,3) else "normal")


with PdfPages(out/"ARGUS-results.pdf") as pdf:
    fig = page("Telemetry led the four policies on mean cost",
               "12 paired traffic and fault schedules   /   48 HTTP trials   /   3,874 requests per policy",
               "HELD-OUT HTTP TEST")
    rows = []
    for code, label in [("round_robin","Round robin"), ("least_connections","Least connections"),
                        ("argus","ARGUS v6"), ("telemetry_heuristic","Telemetry heuristic")]:
        item = data["metrics"][code]
        rows.append([label, f"{item['mean_case_p95_ms']/1000:.3f} s", str(item["failures"]), f"{item['cost']:.4f}"])
    table(fig,.747,["Policy","Mean case p95","Failures","Mean cost"],rows)
    fig.text(.055,.485,"Where did the cost difference come from?",fontsize=15,weight="bold")
    fig.text(.055,.449,"ARGUS minus telemetry, by case. Values below zero favor ARGUS.",fontsize=11,color=slate)
    ax = fig.add_axes([.195,.208,.735,.209])
    for i, row in enumerate(data["paired_cases"]):
        value = row["cost_delta"]
        x = i + i//4
        ax.bar(x, value, color=green if value<0 else orange, width=.72)
        ax.text(x, value + (.018 if value>=0 else -.018),f"{value:+.3f}",fontsize=8.8,
                ha="center",va="bottom" if value<0 else "top")
    ax.set_xlim(-.7,13.7)
    ax.set_ylim(-.125,.40)
    ax.axhline(0,color=ink,lw=.9)
    ax.set_xticks([1.5,6.5,11.5],["Unequal capacity","Slowdown","Both conditions"])
    ax.tick_params(length=0)
    ax.set_ylabel("Mean cost difference")
    fig.text(.055,.117,"ARGUS had lower cost on 4 of 12 schedules. The paired mean difference was +0.0644 (95% bootstrap interval +0.0163 to +0.1116).",fontsize=10.3)
    fig.text(.055,.066,"Cost = t + 0.15 × t² + 5 per failed request, with t capped at 5 seconds. Case p95 includes failed requests and dispatch delay.\nThe five HTTP workers use controlled service delays. Each case carries equal weight. The bootstrap resamples cases within each condition.",fontsize=9.4,color=slate,linespacing=1.5)
    pdf.savefig(fig)
    fig.savefig(out/"comparison.png",dpi=125)
    plt.close(fig)

    fig = page("When did the DQN help an individual request?",
               "Estimated changes for 422 earlier overrides, reconstructed from the queues at each decision.",
               "DECISION ANALYSIS AND RETRAINING")
    ax = fig.add_axes([.265,.55,.66,.205])
    for i,key in enumerate(["steady","spike","recovery"]):
        values = diagnosis["groups"][key]
        left = 0
        for field, color, label in [("faster",green,"Faster"),("unresolved","#d3deea","Within 25 ms"),("slower",orange,"Slower")]:
            count = values[field]
            width = count / values["n"]
            ax.barh(i,width,left=left,height=.59,color=color,label=label if i==0 else None)
            if count:
                ax.text(left+width/2,i,str(count),ha="center",va="center",fontsize=11,
                        color=ink if field=="unresolved" else "white",weight="bold")
            left += width
    ax.set_xlim(0,1)
    ax.invert_yaxis()
    ax.set_yticks([0,1,2],["Steady   (76)","Spike   (315)","Recovery   (31)"])
    ax.tick_params(length=0)
    ax.set_xticks([])
    ax.legend(ncol=3,frameon=False,loc="upper center",bbox_to_anchor=(.5,1.28))
    fig.text(.055,.485,"50 of 51 estimated gains occurred during spikes. Routing to a recovered worker helped in 30 of 34 cases.\nRouting to a worker still under slowdown hurt in 16 of 19. The unchosen worker’s latency is estimated.",fontsize=11.8,linespacing=1.5)
    fig.text(.055,.402,"What changed when the model was retrained?",fontsize=15,weight="bold")
    fig.text(.055,.364,"60 matched simulations   /   18,000 requests per policy   /   identical arrivals, capacities and faults per seed",fontsize=11,color=slate)
    simulation = list(csv.DictReader((out/"simulation/simulation.csv").open()))
    rows = []
    for policy,label in [("v5","Original v5"),("v5_tighter_gate","v5 with stricter rules"),("v6","Retrained v6"),("telemetry","Telemetry heuristic")]:
        group = [r for r in simulation if r["policy"]==policy]
        assert len(group)==60
        rows.append([label,f"{sum(int(r['overrides']) for r in group):,}",str(sum(int(r['failures']) for r in group)),
                     f"{statistics.mean(float(r['cost']) for r in group):.5f}"])
    table(fig,.299,["Simulation policy","Overrides","Failures","Mean cost"],rows)
    fig.text(.055,.037,"Retraining reduced cost relative to the stricter rules alone. The original model and telemetry both had slightly lower mean cost.\nThe simulated and HTTP workloads differ. Use the first page for the measured end-to-end comparison.",fontsize=10,color=slate,linespacing=1.45)
    pdf.savefig(fig)
    fig.savefig(out/"decisions.png",dpi=110)
    plt.close(fig)
