"""Read only the failed recovery's exact receipts and bounded diagnostic errors."""
import json
from pathlib import Path

def read(path):
 if not path.is_file():return None
 try:return json.loads(path.read_text(encoding='utf-8'))
 except (json.JSONDecodeError,UnicodeDecodeError):return {'invalid_saved_json':True,'bytes':path.stat().st_size}

def main():
 root=Path.cwd();execution=root/'runs/gpc-run2/1/execution';state=root/'rbp-chunk-goal-control'
 error=execution/'stderr.log';lines=error.read_text(errors='replace').splitlines() if error.is_file() else []
 report=dict(scope='Saved exact gpc-run2 recovery errors and receipts only; no NPU, imports or replay',execution=read(execution/'execution.json'),
     stderr_bytes=error.stat().st_size if error.is_file() else None,
     error_context=[s[:1100] for s in lines[-4:]],status=read(state/'status.json'),schedule=read(state/'schedule.json'),recovery=read(state/'attempt-001-kill-recovery.json'),hosts=[])
 for number in range(57,65):
  alias=f'ep64-{number}';prefix=state/f'attempt-001-failure-snapshot-{alias}'
  out=prefix.with_suffix('.stdout');err=prefix.with_suffix('.stderr');records=[]
  if out.is_file():
   for line in out.read_text(errors='replace').splitlines():
    try:records.append(json.loads(line))
    except ValueError:pass
  value=records[-1] if records else None
  report['hosts'].append(dict(host=alias,run_exists=value.get('run_exists') if value else None,phases=value.get('phases') if value else None,
      files=len(value.get('files',[])) if value else None,errors=[x[:350] for x in err.read_text(errors='replace').splitlines()[-3:]] if err.is_file() else None))
 print(json.dumps(report))

if __name__=='__main__':main()
