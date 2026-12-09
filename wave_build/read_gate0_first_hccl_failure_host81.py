"""Read first HCCL boundary and matching errors for the terminal Gate0 case."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,re
from pathlib import Path
base=Path('/root/deepep-build-validation/ep16-wave-p3-gate0-b9eaad1-host81-bs256-v1')
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.81',cases=[])
for kind in ['plain','profile']:
 root=base/kind;receipt=root/'benchmark-receipt.json'
 if not receipt.is_file():r['cases'].append(dict(kind=kind,status='NOT_STARTED'));continue
 s=json.loads(receipt.read_text());assert s.get('active') is None,'Case still active; do not inspect as terminal'
 item=dict(kind=kind,status=s['status'],completed=len(s.get('results',{})))
 if s['status']!='FAIL':r['cases'].append(item);continue
 log=root/(s['phase']+'-benchmark.log');lines=log.read_text(errors='replace').splitlines()
 item['first_errors']=[x[:320] for x in lines if any(k in x for k in ['EI000','EJ000','EJ999','E39999','RuntimeError:','HCCL_E_','reason:','Reason:'])][:4]
 item['frames']=[x[:240] for x in lines if 'File "' in x][:3]
 pids=list(dict.fromkeys(re.findall(r'PID[:= ]+(\d+)', '\n'.join(lines))))[:2]
 # If runtime text did not print a PID, torchrun's worker report does.
 if not pids:pids=list(dict.fromkeys(re.findall(r'pid\s*:\s*(\d+)', '\n'.join(lines))))[:2]
 item['plogs']=[]
 for pid in pids:
  candidates=sorted(Path('/root/ascend/log').glob('**/plog-'+pid+'*.log'))[:2]
  for p in candidates:
   if p.stat().st_size>8*1024*1024:continue
   rows=p.read_text(errors='replace').splitlines()
   selected=[x[:300] for x in rows if '[ERROR]' in x and any(k.lower() in x.lower() for k in ['hccl','socket','parameter','invalid','port','network','config','rank'])][:3]
   item['plogs'].append(dict(file=p.name,first_errors=selected))
 r['cases'].append(item)
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=120)
Path('gate0-hccl-first.stdout.log').write_text(q.stdout);Path('gate0-hccl-first.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved HCCL diagnosis failed; inspect query logs'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
