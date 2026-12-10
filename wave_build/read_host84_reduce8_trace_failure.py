"""Inspect saved scan-span BS512 failure and completed evidence without replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json,subprocess,concurrent.futures
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/reduce8-ready16-timeline-v1')
s=json.loads((root/'receipt.json').read_text());log=root/'bs256-w32-trace.log';lines=log.read_text(errors='replace').splitlines()
keys=('exitcode','Signal ','Root Cause','RuntimeError:','AssertionError:','Mismatched elements','Greatest absolute','Greatest relative','Clock alignment','BS=512','timed out','Timeout','ERROR','error code','Failed','failed','HCCL')
evidence=[dict(line=i+1,text=line[:240]) for i,line in enumerate(lines) if any(k in line for k in keys)]
output=root/'bs256-w32-trace';correct=[json.loads(f.read_text()) for f in output.glob('rank-*/bs-*-correctness.json')]
aggregates=[json.loads(f.read_text()) for f in output.glob('bs-*-rank-mean.json')]
result=dict(read_only=True,device_launch=False,test_reexecuted=False,status=s['status'],completed=s['completed'],active=s.get('active'),log_bytes=log.stat().st_size,evidence=evidence[:10],correctness_files=len(correct),exact_ranks=sum(r.get('correctness')=='PASS' for r in correct),saved_measurements=[{k:r.get(k) for k in ('bs','slow_mean_us','slow_p99_us','clock_quality','samples')} for r in aggregates],signed_replays=sorted({r.get('signed_replays',0) for r in correct}))
def health(device):
 try:
  q=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=15)
  return dict(device=device,exit_code=q.returncode,health=[x.strip()[:100] for x in q.stdout.splitlines() if 'Health Status' in x or 'Error Code' in x])
 except subprocess.TimeoutExpired:return dict(device=device,status='TIMEOUT')
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:result['health']=list(pool.map(health,range(16)))
t=json.dumps(result,separators=(',',':'));assert len(t.encode())<=4096;print(t)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('scan-span-bs512-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved evidence read failed; inspect green-local stderr'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
