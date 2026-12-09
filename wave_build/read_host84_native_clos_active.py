"""Inspect previously launched candidate without replaying or modifying it."""
import runpy,subprocess,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=(HERE/'read_native_clos_active_remote.py').read_text(),capture_output=True,text=True,timeout=120)
 Path('native-active-read.stdout.log').write_text(q.stdout);Path('native-active-read.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Saved-state read failed'
 result=json.loads(q.stdout);text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
