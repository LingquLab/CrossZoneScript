"""Read saved offline-build failures and recovery cancellation state only."""
import json
from pathlib import Path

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
 print(json.dumps(report))

if __name__=='__main__':main()
