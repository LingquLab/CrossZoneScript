"""Read only the first P3 HCCL/AICPU failure's preserved process logs."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,re
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-p3-first4-f70dcf5-host79-bs256-v1')
s=json.loads((root/'benchmark-receipt.json').read_text());assert s['status']=='FAIL' and s.get('active') is None
log=root/'reduce8-mem-w32-o6-benchmark.log'
with log.open('rb') as f:lines=f.read(2*1024*1024).decode('utf-8',errors='replace').splitlines()
first=next((i for i,line in enumerate(lines) if 'RuntimeError:' in line),len(lines))
pids=[]
for line in lines:
 m=re.search(r'PID:\s*(\d+)',line)
 if m and m.group(1) not in pids:pids.append(m.group(1))
d=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.79',boundary='Initial HcclAllreduce before SHMEM/Wave',earlier_errors=[x[:260] for x in lines[:first] if re.search(r'\bERROR\b|\bEI\d{4}\b|\bERR\d{5}\b',x)][:3],plogs=[])
for pid in pids[:2]:
 files=sorted(Path('/root/ascend/log/debug/plog').glob('plog-'+pid+'_20261209*'))[:1]
 for p in files:
  with p.open('rb') as f:raw=f.read(2*1024*1024)
  errors=[x[:310] for x in raw.decode('utf-8',errors='replace').splitlines() if '[ERROR]' in x]
  d['plogs'].append(dict(file=p.name,bytes=p.stat().st_size,truncated=len(raw)<p.stat().st_size,first_errors=errors[:3]))
text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=120)
Path('p3-hccl-plog.stdout.log').write_text(q.stdout);Path('p3-hccl-plog.stderr.log').write_text(q.stderr)
assert q.returncode==0,'P3 HCCL saved log read failed; do not replay test'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
