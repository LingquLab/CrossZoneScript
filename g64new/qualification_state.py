"""Read qualification setup evidence and scoped directory state only."""
from connection import *
saved=[]
for name in ['official-hccl-aicpu-build.out','official-hccl-aicpu-build.err']:
 p=evidence/'cases'/name
 if p.exists():saved.append(dict(file=name,tail=p.read_text(errors='replace')[-1800:]))
print(json.dumps(dict(saved=saved)),flush=True)
code=r'''
from pathlib import Path
import json,hashlib,subprocess
base=Path(BASE)
r={}
for name in ['hccl-test','hccl-test/bin/alltoall_test','hccl-test-build.log','results/official-hccl-aicpu','hccl-alltoall']:
 p=base/name;d=dict(exists=p.exists(),is_dir=p.is_dir())
 if p.is_file():
  d['bytes']=p.stat().st_size
  if name.endswith('.log'):d['tail']=p.read_text(errors='replace')[-2500:]
  else:d['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
 if p.is_dir():d['entry_count']=len(list(p.iterdir()));d['rank_log_count']=len(list(p.glob('rank*.log')))
 r[name]=d
lines=subprocess.check_output(['ps','-eo','pid,args'],text=True).splitlines()
r['matching_pids']=[s.split(None,1)[0] for s in lines if str(base) in s and 'python3 -c' not in s][:20]
print('__QUAL_STATE__'+json.dumps(r))
'''.replace('BASE',repr(base))
p=cloud(0,shlex.join(['python3','-c',code]),timeout=60)
(evidence/'qualification-state.out').write_bytes(p.stdout);(evidence/'qualification-state.err').write_bytes(p.stderr)
assert p.returncode==0
print(json.dumps(json.loads(p.stdout.decode().rsplit('__QUAL_STATE__',1)[1])),flush=True)
