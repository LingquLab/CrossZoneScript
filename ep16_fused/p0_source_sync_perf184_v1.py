"""Profile the passed P0 header with the established three-shape protocol."""
import pathlib, subprocess, sys
from transport import find_ssh
here=pathlib.Path(__file__).parent
remote=(here/'p0_occupancy_helpers.py').read_text()+'\n'+(here/'p0_source_sync_perf184_remote.py').read_text()
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=remote,text=True,capture_output=True,timeout=2000)
print(p.stdout.strip())
if p.returncode:
 print('P0 performance run failed; inspect receipt before retry. '+p.stderr[-500:],file=sys.stderr)
 raise SystemExit(1)
