"""Read remaining handoff waits from the completed 16-replica diagnostic."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=(HERE/'read_ready16_timeline_remote.py').read_text(),capture_output=True,text=True,timeout=120)
 Path('ready16-timeline-read.stdout.log').write_text(q.stdout);Path('ready16-timeline-read.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Saved timeline read failed'
 report=json.loads(q.stdout);text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096;print(text)
