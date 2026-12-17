"""Wait for the local comparison, then export its unmodified artifacts and verify."""
from pathlib import Path
import json
import subprocess
import sys
import time
import urllib.request


def status():
    with urllib.request.urlopen("http://127.0.0.1:18702/status", timeout=5) as stream:
        return json.load(stream)


out = Path(sys.argv[1])
if out.exists():
    raise FileExistsError(out)
run = status()["run"]
assert run.replace("T","").isdigit()
last = None
while True:
    state = status()
    if state["run"] != run:
        raise RuntimeError("A different run is active")
    if state!=last:
        print(state,flush=True)
        last=state
    if state["status"]!="running":
        break
    time.sleep(3)
subprocess.run(["docker","compose","cp","bench:/runs/"+run,str(out)],check=True)
if state["status"]!="finished":
    raise RuntimeError(state)
subprocess.run([sys.executable,"audit.py",str(out),"--live"],check=True)
