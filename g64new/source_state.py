"""Inspect a failed source stage without changing or replaying it."""
from connection import *
import hashlib
saved=[]
for pattern in ['physicalfix-source-*.err','physicalfix-source-*.out','mpi64-0.out']:
 for p in sorted(evidence.glob(pattern)):
  saved.append(dict(file=p.name,tail=p.read_text(errors='replace')[-2000:]))
print(json.dumps(dict(saved=saved)),flush=True)
remote=base+'/physicalfix'
script=r'''
from pathlib import Path
import json,os,subprocess,hashlib
p=Path(REMOTE)
result=dict(exists=p.exists(),is_dir=p.is_dir(),entries=[])
if p.is_dir():
 result['entries']=[dict(name=q.name,is_dir=q.is_dir(),bytes=q.stat().st_size) for q in sorted(p.iterdir())][:30]
 identity=p/'source-identity.json'
 if identity.exists():
  try:
   manifest=json.loads(identity.read_text());result['revision']=manifest.get('revision')
   result['source_files']=len(manifest.get('sha256',{}));bad=[]
   for name,digest in manifest.get('sha256',{}).items():
    q=p/name
    if not q.is_file() or hashlib.sha256(q.read_bytes()).hexdigest()!=digest:bad.append(name)
   result['bad_source_count']=len(bad);result['bad_source_examples']=bad[:5]
  except Exception as exc:result['manifest_error']=type(exc).__name__
 for name in ['off/configure.log','off/build.log','off/harness-build.log','build-off.log']:
  log=p/name
  if log.exists():result[name]=log.read_text(errors='replace')[-1800:]
# Only report counts for processes referencing this exact task namespace.
lines=subprocess.check_output(['ps','-eo','pid,args'],text=True).splitlines()
result['matching_processes']=[line.split(None,1)[0] for line in lines if NAMESPACE in line and 'python3 -c' not in line and 'sshd:' not in line][:30]
print('__SOURCE_STATE__'+json.dumps(result))
'''.replace('REMOTE',repr(remote)).replace('NAMESPACE',repr(base))
p=cloud(0,shlex.join(['python3','-c',script]),timeout=90)
(evidence/'source-state.out').write_bytes(p.stdout);(evidence/'source-state.err').write_bytes(p.stderr)
assert p.returncode==0,'source state query failed; inspect saved error'
print(json.dumps(json.loads(p.stdout.decode().rsplit('__SOURCE_STATE__',1)[1])),flush=True)
