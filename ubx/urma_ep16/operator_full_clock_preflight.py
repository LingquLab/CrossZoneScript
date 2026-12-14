"""Read the authorized server79 prerequisites without changing or launching workloads."""
import json
from pathlib import Path
import runpy

folder=Path(__file__).resolve().parent
remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
r=remote('root@90.90.93.79',['python3','-'],(folder/'operator_full_clock_preflight_remote.py').read_bytes(),timeout=150)
Path('operator-full-clock-preflight79.green.log').write_bytes(r.stdout+r.stderr)
assert r.returncode==0,'preflight failed; green log retained'
row=json.loads(r.stdout);value=json.dumps(row,separators=(',',':'))
assert len(value.encode())<10000
print(value)
