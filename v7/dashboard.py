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
                                ("Target workers","exam_target"),("DQN online","exam_agent_ready")]):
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
