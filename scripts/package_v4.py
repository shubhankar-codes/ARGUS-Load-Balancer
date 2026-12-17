"""Package completed, audited v4 evidence and the exact local source."""
import hashlib,json,zipfile
from pathlib import Path
repo=Path(__file__).resolve().parents[1];out=repo.parents[1]/'outputs'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
r=json.loads((out/'unseen-v4/conditions-results.json').read_text())
assert r['audit']['request_rows']==14892 and len(r['runs'])==48 and r['original_profiles_restored']
pre=json.loads((out/'unseen-v4/preflight.json').read_text())
for name,value in pre['source_sha256'].items():assert sha(repo/name)==value,name
excluded={'.git','__pycache__','.venv','node_modules','model_weights','prometheus_data','grafana_data','.idea','.vscode'}
files=[p for p in repo.rglob('*') if p.is_file() and not set(p.relative_to(repo).parts)&excluded
       and p.suffix not in {'.pyc','.log'} and p.name!='.DS_Store']
source={str(p.relative_to(repo)):sha(p) for p in sorted(files)}
for folder in ['unseen-v4','retraining-v4']:
    root=out/folder
    (root/'source-sha256.json').write_text(json.dumps(source,indent=2)+'\n')
    evidence={str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*'))
              if p.is_file() and p.name!='artifact-sha256.json'}
    (root/'artifact-sha256.json').write_text(json.dumps(evidence,indent=2)+'\n')
archive=out/'ARGUS-v4-unseen-bundle.zip';assert not archive.exists(),'Preserve earlier archives'
with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    z.writestr('ARGUS-v4/START-HERE.md','# ARGUS v4\n\nOpen [the start guide](outputs/START-V4.md) and [the audited results](outputs/unseen-v4/METHOD-AND-RESULTS.md).\n\nSource is in `work/ARGUS-Load-Balancer`. The prior v3 bundle is preserved under `outputs`.\n')
    for name in source:z.write(repo/name,'ARGUS-v4/work/ARGUS-Load-Balancer/'+name)
    z.write(out/'START-V4.md','ARGUS-v4/outputs/START-V4.md')
    for folder in ['unseen-v4','retraining-v4','unseen-v3','retraining-v3','conditions-v2']:
        for p in sorted((out/folder).rglob('*')):
            if not p.is_file() or p.name=='.DS_Store':continue
            if folder not in ['unseen-v4','retraining-v4'] and p.suffix=='.pt':continue
            z.write(p,'ARGUS-v4/outputs/'+str(p.relative_to(out)))
    z.write(out/'ARGUS-v3-unseen-bundle.zip','ARGUS-v4/outputs/ARGUS-v3-unseen-bundle.zip')
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    names=z.namelist();assert len(names)==len(set(names))
    for name,value in source.items():assert hashlib.sha256(z.read('ARGUS-v4/work/ARGUS-Load-Balancer/'+name)).hexdigest()==value
(out/'ARGUS-v4-unseen-bundle.sha256').write_text(sha(archive)+'  '+archive.name+'\n')
print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'entries':len(names),'sha256':sha(archive),'integrity':'passed'},indent=2))
