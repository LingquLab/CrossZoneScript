"""Read saved .184 preparation and bounded errors without installing or testing."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import hashlib,json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-p2p3-portable-host184-bs256-v1')
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.184',root_exists=root.exists())
f=root/'prepare-receipt.json'
if f.is_file():
 d=json.loads(f.read_text());r['prepare']={k:d.get(k) for k in ['status','phase','device_launch','error_type','checks','provenance']}
f=root/'manifest.json'
if f.is_file():
 d=json.loads(f.read_text());r['manifest']={label:{k:v.get(k) for k in ['revision','framework','device_compiler_sha256','wheel_sha256']} for label,v in d['runtimes'].items()}
r['logs']=[]
for f in sorted(root.glob('*.log')):
 if f.stat().st_size>1024*1024:continue
 text=f.read_text(errors='replace');errors=[x[:300] for x in text.splitlines() if any(k in x for k in ['AssertionError','ImportError','RuntimeError','ERROR:','ModuleNotFoundError','error:'])]
 if errors:r['logs'].append(dict(file=f.name,bytes=f.stat().st_size,first_errors=errors[:2]))
 elif f.name.endswith('cpu-import.stdout.log'):
  try:r['logs'].append(dict(file=f.name,probe=json.loads(text)))
  except ValueError:pass
compiler=Path('/usr/local/Ascend/cann-9.3.0/tools/bisheng_compiler/bin/bisheng')
r['compiler']=dict(exists=compiler.is_file(),sha256=hashlib.sha256(compiler.read_bytes()).hexdigest() if compiler.is_file() else None)
r['variant_roots']={label:(root/label).exists() for label in ['p2','p3']}
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=3500
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('portable-failure-read.stdout.log').write_text(q.stdout);Path('portable-failure-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved setup diagnostic failed'
d=json.loads(q.stdout)
# Also inspect the previous Bridge task's own saved stderr; no raw logs are exported.
for parent in Path.cwd().resolve().parents:
 prior=parent/'ep16-portable-p2p3-bs256-host184'/'1'
 if prior.is_dir():
  files=list(prior.rglob('portable-install.stderr.log'))[:1]
  if files:
   text=files[0].read_text(errors='replace')
   d['bridge_errors']=[s[:250] for s in text.splitlines() if any(x in s for x in ['AssertionError','SyntaxError','ImportError','RuntimeError','Error:'])][:2]
  break
text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
