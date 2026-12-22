"""Export the standalone portal and its paired comparison."""
from pathlib import Path
import hashlib
import json
import zipfile

repo = Path(__file__).resolve().parents[1]
root = repo.parents[1]
out = root / "outputs"
study = out/"argus-v7"
audit = json.loads((study/"final/audit.json").read_text())
assert audit['monitoring']['verified_headlines']==6
assert all(audit[p]['requests']==3456 for p in ['ARGUS','NGINX'])
files = [p for p in (repo/'v7').iterdir() if p.is_file() and p.name not in ('.DS_Store','checkpoint.pt')]
files += [repo/'common.py',repo/'router/requirements.txt']
files += [repo/'gpu_agent'/name for name in ['Dockerfile','argus-v5.pt','requirements.txt','main.py','simulator_v5.py','train_v5.py','train_offline.py','compare_v6.py','train_v6.py']]
files += [p for p in study.rglob('*') if p.is_file() and p.name!='.DS_Store']
archive = out/'ARGUS-v7.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    z.writestr('ARGUS-v7/START-HERE.md','# ARGUS v7\n\nOpen [the experiment](outputs/argus-v7/exam-comparison.pdf) and [the run guide](work/ARGUS-Load-Balancer/v7/README.md). Run ./start.sh from work/ARGUS-Load-Balancer/v7 with Docker Desktop running.\n')
    for file in files:
        z.write(file,'ARGUS-v7/'+str(file.relative_to(root)))
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    for file in files:
        assert z.read('ARGUS-v7/'+str(file.relative_to(root)))==file.read_bytes()
print(archive,archive.stat().st_size,hashlib.sha256(archive.read_bytes()).hexdigest())
