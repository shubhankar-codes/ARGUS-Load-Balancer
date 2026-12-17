"""Bundle the audited complete v5 run, root-cause evidence and preserved partial attempts."""
import hashlib,json,zipfile
from pathlib import Path
repo=Path(__file__).resolve().parents[1];out=repo.parents[1]/'outputs'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
r=json.loads((out/'unseen-v5/conditions-results.json').read_text())
expected=4*sum(len(case['trace']) for case in r['plan']['scenarios'])
assert r['audit']['request_rows']==expected==15088 and len(r['runs'])==48 and r['original_profiles_restored']
assert r['controller']=='docker-shared-clock'
pre=json.loads((out/'unseen-v5/preflight.json').read_text())
for name,value in pre['source_sha256'].items():assert sha(repo/name)==value,name
excluded={'.git','__pycache__','.venv','node_modules','model_weights','prometheus_data','grafana_data','.idea','.vscode'}
files=[p for p in repo.rglob('*') if p.is_file() and not set(p.relative_to(repo).parts)&excluded and p.suffix not in {'.pyc','.log'} and p.name!='.DS_Store']
source={str(p.relative_to(repo)):sha(p) for p in sorted(files)}
folders=['unseen-v5','retraining-v5','calibration-v5','unseen-v5-initial-clock','unseen-v5-host-clock']
for folder in ['unseen-v5','retraining-v5']:
 root=out/folder;(root/'source-sha256.json').write_text(json.dumps(source,indent=2)+'\n')
 artifact={str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*')) if p.is_file() and p.name!='artifact-sha256.json'}
 (root/'artifact-sha256.json').write_text(json.dumps(artifact,indent=2)+'\n')
archive=out/'ARGUS-v5-root-cause-bundle.zip';assert not archive.exists(),'Preserve existing bundles'
with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 z.writestr('ARGUS-v5/START-HERE.md','# ARGUS v5\n\nOpen [the start guide](outputs/START-V5.md) and [root-cause evidence and results](outputs/unseen-v5/METHOD-AND-RESULTS.md).\n\nSource: work/ARGUS-Load-Balancer. The prior v4 bundle is preserved under outputs. Both infrastructure-aborted attempts remain separate; duplicate partial-run checkpoint files are omitted because the same frozen policy is supplied with the complete run.\n')
 for name in source:z.write(repo/name,'ARGUS-v5/work/ARGUS-Load-Balancer/'+name)
 z.write(out/'START-V5.md','ARGUS-v5/outputs/START-V5.md')
 for folder in folders:
  for p in sorted((out/folder).rglob('*')):
   if not p.is_file() or p.name=='.DS_Store':continue
   if folder in ['unseen-v5-initial-clock','unseen-v5-host-clock'] and p.suffix=='.pt':continue
   z.write(p,'ARGUS-v5/outputs/'+str(p.relative_to(out)))
 z.write(out/'ARGUS-v4-unseen-bundle.zip','ARGUS-v5/outputs/ARGUS-v4-unseen-bundle.zip')
with zipfile.ZipFile(archive) as z:
 assert z.testzip() is None
 names=z.namelist();assert len(names)==len(set(names))
 for name,value in source.items():assert hashlib.sha256(z.read('ARGUS-v5/work/ARGUS-Load-Balancer/'+name)).hexdigest()==value
(out/'ARGUS-v5-root-cause-bundle.sha256').write_text(sha(archive)+'  '+archive.name+'\n')
print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'entries':len(names),'sha256':sha(archive),'integrity':'passed'},indent=2))
