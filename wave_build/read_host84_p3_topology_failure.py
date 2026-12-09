"""Read failed BS512 evidence without launching or changing tests."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=(HERE/'read_p3_topology_failure_remote.py').read_text(),capture_output=True,text=True,timeout=120)
 Path('p3-topology-failure-read.stdout.log').write_text(q.stdout);Path('p3-topology-failure-read.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Saved-state read failed'
 report=json.loads(q.stdout);text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096;print(text)
