"""Read saved scan-span preparation failure; never launch a device test."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/scan-span-ab-v1')
state=json.loads((root/'receipt.json').read_text());builds=[]
for mode in ('incoming','cores','both'):
 build=root/(mode+'-build');receipt=build/'prepare-receipt.json'
 if not receipt.exists():continue
 r=json.loads(receipt.read_text());errors=[]
 for log in sorted(build.glob('*.log')):
  lines=log.read_text(errors='replace').splitlines()
  for line in lines:
   if any(k in line for k in ('error:','Error:','AssertionError','FAILED','fatal error')):errors.append(dict(file=log.name,text=line[:450]))
 builds.append(dict(variant=mode,status=r.get('status'),phase=r.get('phase'),error_type=r.get('error_type'),checks=r.get('checks'),first_errors=errors[:5]))
result=dict(read_only=True,device_launch=False,test_reexecuted=False,status=state['status'],completed=state['completed'],active=state.get('active'),builds=builds)
s=json.dumps(result,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('scan-span-prepare-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved preparation read failed; inspect green-local stderr'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
