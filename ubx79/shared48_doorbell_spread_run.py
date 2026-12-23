import json
import pathlib
import subprocess
import sys

script = pathlib.Path(__file__).with_name('shared48_doorbell_spread_server.py').read_bytes()
p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=5',
                    '-o', 'ServerAliveCountMax=6', 'root@90.90.93.79', 'python3 -'],
                   input=script, capture_output=True, timeout=100)
stage = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
(stage/'shared48-doorbell-spread-stdout.json').write_bytes(p.stdout)
(stage/'shared48-doorbell-spread-stderr.log').write_bytes(p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr.decode(errors='replace')[-2000:]); raise SystemExit(p.returncode)
v = json.loads(p.stdout)
assert v['read_only'] and len(v['cases']) == 2
assert len(p.stdout) < 13000
print(json.dumps(v))
