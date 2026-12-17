"""Read the saved first failed chunk attempt's stderr without replaying work."""
import json,shlex
from control_common import Control,ROOT,RUNC

def main():
 control=Control()
 code=r'''
import json
from pathlib import Path
r=Path(ROOT_PATH)/'run-candidate-chunk-001';p=r/'torchrun.stderr';s=p.read_text(errors='replace')
print(json.dumps(dict(scope='Saved exact failed task stderr only; no replay',bytes=p.stat().st_size,first=s[:6500],tail=s[-1500:] if len(s)>6500 else '')))
'''.replace('ROOT_PATH',repr(ROOT))
 row=control.call('ep64-57',RUNC+shlex.quote(code),label='attempt-001-first-stderr',timeout=60)
 assert row['ssh_exit']==0 and row.get('result'),dict(phase='saved-error',exit=row['ssh_exit'],errors=row.get('error_tail'))
 print(json.dumps(row['result']))

if __name__=='__main__':main()
