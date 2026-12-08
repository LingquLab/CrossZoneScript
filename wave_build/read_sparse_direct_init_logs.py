"""Read SDK errors in the failed Direct initialization's time window."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import datetime,json,re
root=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')
receipt=json.loads((root/'benchmark-receipt.json').read_text())
assert receipt['status']=='FAIL' and not receipt.get('active')
log=root/'direct-benchmark.log';lines=log.read_text(errors='replace').splitlines()
start=datetime.datetime.fromisoformat(receipt['current_occupancy']['checked_at_utc']).timestamp()
end=datetime.datetime.fromisoformat(receipt['post_occupancy']['checked_at_utc']).timestamp()
rows=[]
folder=Path('/root/shmem/log')
files=sorted((p for p in folder.glob('*.log') if start-5<=p.stat().st_mtime<=end+10),key=lambda p:p.stat().st_mtime,reverse=True)
for p in files[:8]:
 errors=[s[:650] for s in p.read_text(errors='replace').splitlines() if 'error' in s.lower() or 'fail' in s.lower()]
 if errors:rows.append(dict(file=p.name,first_errors=errors[:5]))
bench=[s[:500] for s in lines if any(t in s.lower() for t in ['error:', 'error at','failed','invalid','not support'])][:12]
print(json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,matching_logs=len(files),shmem_errors=rows,benchmark_errors=bench,topology_exists=Path('/etc/hccl_rootinfo.json').is_file()),separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Saved SDK initialization diagnostic failed'
print(q.stdout.strip())
