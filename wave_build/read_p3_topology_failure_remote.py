import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-p3-b9eaad1-topology-mem-eager-v1')
p=json.loads((root/'screen-receipt.json').read_text())
assert p['revision']=='b9eaad13e11e2f47f369e5e5ff8e216842ddd126'
log=root/'bs512-reduce8.log';lines=log.read_text(errors='replace').splitlines()
numeric=[];frames=[]
for i,line in enumerate(lines):
 if ('check failed:' in line or 'Mismatched elements:' in line or 'Greatest absolute difference:' in line or 'Greatest relative difference:' in line) and len(numeric)<16:numeric.append(line[:350])
 if 'test_combine.py", line' in line and len(frames)<8:frames.extend(s[:350] for s in lines[i:i+3])
output=root/'bs512-reduce8'
files=list(output.glob('rank-*/bs-*-correctness.json'))
rows=[json.loads(f.read_text()) for f in files]
report=dict(read_only=True,device_launch=False,test_reexecuted=False,revision=p['revision'],status=p['status'],active=p.get('active'),completed=p['completed'],numerical_errors=numeric,harness_frames=frames,correctness_files=len(rows),profile_directories=len(list(output.glob('rank-*/bs-*-profile'))),log_bytes=log.stat().st_size)
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096;print(text)
