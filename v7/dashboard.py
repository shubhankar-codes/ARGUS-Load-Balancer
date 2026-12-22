"""Provision a live dashboard with client-observed benchmark results."""
import json
from pathlib import Path

panels = []


def panel(name, kind, x, y, width, height, queries, unit="short"):
    panels.append(dict(id=len(panels)+1,type=kind,title=name,gridPos=dict(x=x,y=y,w=width,h=height),
        datasource=dict(type="prometheus",uid="argus7"),
        targets=[dict(refId=chr(65+i),expr=query,legendFormat=legend,instant=kind!="timeseries")
                 for i,(query,legend) in enumerate(queries)],
        fieldConfig=dict(defaults=dict(unit=unit,min=0,color=dict(mode="palette-classic")),overrides=[]),
        options=dict(reduceOptions=dict(calcs=["lastNotNull"],values=False,fields=""),
                     textMode="value_and_name",graphMode="none",colorMode="value",
                     legend=dict(showLegend=True,placement="bottom",displayMode="list"))))


panels.append(dict(id=1,type="text",title="Exam results • live comparison",
                   gridPos=dict(x=0,y=0,w=24,h=4),options=dict(mode="markdown",content=
    "**ARGUS → NGINX → NGINX → ARGUS** · Four trials, 1,728 database lookups each. "
    "Both routes share a CPU and queue autoscaler with two to five application processes. "
    "Each trial includes 12 seconds at 135 requests/s. Compare totals when all four trials are complete.\n\n"
    "[Open portal](http://localhost:18700/) · [Run controls](http://localhost:18702/) · "
    "[Show last 5 minutes](?from=now-5m&to=now&refresh=5s)")))
for i,(name,expr) in enumerate([("Trials complete / 4","exam_progress"),("Ready workers","sum(exam_ready)"),
                                ("Target workers","exam_target"),("Double DQN online","exam_agent_ready")]):
    panel(name,"stat",i*6,4,6,4,[(expr,name)])
for i,(name,key,unit) in enumerate([("Client p95","p95_ms","ms"),("Successful within 1 s","within_1s","short"),
                                   ("Failed or invalid","failed","short")]):
    panel(name,"stat",i*8,8,8,5,[(f'exam_run{{metric="{key}"}}','{{policy}}')],unit)
panel("Checked responses per second","timeseries",0,13,12,8,
      [('sum by (policy) (rate(exam_checks_total[5s]))','{{policy}}')],"reqps")
panel("Worker pool • automatic scale out and drain","timeseries",12,13,12,8,
      [('sum(exam_ready)','Ready'),('exam_target','Target'),('sum(exam_running)','Running')])
panel("Worker CPU • one core = 100%","timeseries",0,21,12,8,[('exam_cpu','Worker {{worker}}')],"percent")
panel("Waiting for a lookup","timeseries",12,21,12,8,[('exam_queued','Worker {{worker}}')])
panel("Readiness • 1 = accepting traffic","timeseries",0,29,12,8,[('exam_ready','Worker {{worker}}')])
panel("ARGUS decisions per second","timeseries",12,29,12,8,[('rate(exam_decisions_total[5s])','{{mode}}')],"reqps")
panel("Worker memory","timeseries",0,37,12,8,[('exam_rss','Worker {{worker}}')],"bytes")
panel("Successful lookups by worker","timeseries",12,37,12,8,
      [('sum by (worker) (rate(exam_worker_requests_total[5s]))','{{worker}}')],"reqps")
dashboard = dict(uid="argus7",title="ARGUS v7 | Exam traffic",schemaVersion=39,version=1,
                 refresh="5s",time=dict(**{"from":"now-5m","to":"now"}),panels=panels)
Path("v7.json").write_text(json.dumps(dashboard,indent=2))

# Separate gauges keep the original four-trial demo independent.
panels = [dict(id=1,type="text",title="What does Double DQN add?",
               gridPos=dict(x=0,y=0,w=24,h=4),options=dict(mode="markdown",content=
    "**ARGUS** uses guarded Double DQN predictions. **Telemetry** runs the same router without inference. "
    "**NGINX** uses least connections. Each route receives the same six schedules of 1,728 lookups. "
    "Wait for 18 completed trials before comparing totals. Positive savings mean ARGUS was faster.\n\n"
    "[Start a comparison](http://localhost:18702/) · [Student portal](http://localhost:18700/)"))]
panel("Trials complete / 18","stat",0,4,5,4,[("exam_ablation_completed","Trials")])
panel("Double DQN overrides","stat",5,4,5,4,[('exam_ablation{metric="overrides",policy="ARGUS"}','Learned choices')])
for i,(key,title) in enumerate([("mean_ms","Mean"),("p95_ms","P95")]):
    expr = ('vector(100 * (1 - scalar(exam_ablation{policy="ARGUS",metric="%s"}) / '
            'scalar(exam_ablation{policy="Telemetry",metric="%s"}))) '
            'and on() (exam_ablation_completed == 18)') % (key,key)
    panel(title+" latency saved vs telemetry • final","stat",10+i*7,4,7,4,
          [(expr,"Double DQN savings")],"percent")
    del panels[-1]["fieldConfig"]["defaults"]["min"]
for i,(key,title,unit) in enumerate([("mean_ms","Mean latency","ms"),("p95_ms","P95 latency","ms"),
                                     ("within_1s","Correct within 1 second","short"),("failed","Failures","short")]):
    panel(title,"stat",i*6,8,6,6,[(f'exam_ablation{{metric="{key}"}}','{{policy}}')],unit)
panel("Active route during replay","timeseries",0,14,12,7,[("exam_current","{{policy}}")])
panel("Ready workers","timeseries",12,14,12,7,[("sum(exam_ready)","Workers")])
panel("Responses per second","timeseries",0,21,12,7,
      [('sum by (policy) (rate(exam_checks_total[5s]))','{{policy}}')],"reqps")
panel("Routing decisions per second","timeseries",12,21,12,7,[('rate(exam_decisions_total[5s])','{{mode}}')],"reqps")
for item in panels:
    if any(target["legendFormat"] == "{{policy}}" for target in item.get("targets", [])):
        item["fieldConfig"]["overrides"] = [
            dict(matcher=dict(id="byName", options=key),
                 properties=[dict(id="displayName", value=label)])
            for key,label in [("ARGUS","With Double DQN"),("Telemetry","Without Double DQN"),
                              ("NGINX","NGINX least connections")]]
dashboard.update(uid="argus7dqn", title="ARGUS v7 | Double DQN contribution",panels=panels,time={"from":"now-15m","to":"now"})
Path("dqn.json").write_text(json.dumps(dashboard,indent=2))
