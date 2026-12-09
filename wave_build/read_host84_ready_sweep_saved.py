"""Read saved sweep receipts and bounded prior stderr; never rerun candidates."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
if __name__=='__main__':
 runs=next((p for p in HERE.parents if p.name=='runs'),None)
 errors=[]
 if runs:
  prior=runs/'ep16-host84-p3-ready-replica-sweep'/'1'
  for path in list(prior.rglob('p3-fm-urma-clos-profile-eager.stderr.log'))[:2]:
   lines=path.read_text(errors='replace').splitlines()
   errors.extend(line[:250] for line in lines if any(key in line for key in ('AssertionError','RuntimeError','KeyError','SyntaxError','IndentationError')))
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=(HERE/'read_ready_sweep_saved_remote.py').read_text(),capture_output=True,text=True,timeout=120)
 Path('ready-sweep-saved.stdout.log').write_text(q.stdout);Path('ready-sweep-saved.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Saved-state read failed'
 report=json.loads(q.stdout);report['prior_execution_errors']=errors[:3]
 text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096;print(text)
