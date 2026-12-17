"""Read saved offline-build failures and recovery cancellation state only."""
import json,shlex
from pathlib import Path
from control_common import Control,ROOT,RUNC

def read(path):
 if not path.is_file():return None
 try:return json.loads(path.read_text(encoding='utf-8'))
 except (ValueError,UnicodeDecodeError):return {'invalid_json':True,'bytes':path.stat().st_size}

def main():
 root=Path.cwd();state=root/'rbp-chunk-goal-control'
 out=state/'offline-mte-combine-ep64-63.stdout';err=state/'offline-mte-combine-ep64-63.stderr'
 records=[]
 if out.is_file():
  for line in out.read_text(errors='replace').splitlines():
   try:records.append(json.loads(line))
   except ValueError:pass
 report=dict(scope='Saved exact offline-build result and cancellation receipts only; no compile or replay',build=records[-1] if records else None,
     saved_stderr_tail=[s[:650] for s in err.read_text(errors='replace').splitlines()[-6:]] if err.is_file() else None,
     controller_execution=read(root/'runs/gpc-run3/1/execution/execution.json'),status=read(state/'status.json'),schedule=read(state/'schedule.json'),
     second_attempt_started=read(state/'attempt-002-started.json'))
 raw=out.read_text(errors='replace') if out.is_file() else ''
 report['saved_stdout']=dict(bytes=out.stat().st_size if out.is_file() else None,first=raw[:1000],tail=raw[-1800:] if len(raw)>1000 else '')
 code=r'''
import json
from pathlib import Path
r=Path(ROOT_PATH)/'build/dispatch-mte-combine';p=r/'result.json';errors={}
for name in ('compile.stderr','link.stderr'):
 f=r/name
 if f.is_file():errors[name]=[s[:650] for s in f.read_text(errors='replace').splitlines() if 'error:' in s or 'static_assert' in s][:6]
print(json.dumps(dict(directory_exists=r.is_dir(),result=json.loads(p.read_text()) if p.is_file() else None,errors=errors,files=[f.name for f in r.iterdir()] if r.is_dir() else [])))
'''.replace('ROOT_PATH',repr(ROOT))
 row=Control().call('ep64-63',RUNC+shlex.quote(code),label='offline-mte-result-query',timeout=60)
 report['remote_saved_build']=row
 print(json.dumps(report))

if __name__=='__main__':main()
