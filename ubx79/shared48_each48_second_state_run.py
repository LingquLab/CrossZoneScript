import json
import pathlib
import subprocess
import sys
script = pathlib.Path(__file__).with_name('shared48_each48_second_state_server.py').read_bytes()
p = subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.79','python3 -'],input=script,capture_output=True,timeout=120)
stage = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
(stage/'shared48-each48-second-state-stdout.json').write_bytes(p.stdout)
(stage/'shared48-each48-second-state-stderr.log').write_bytes(p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr.decode(errors='replace')[-1800:]); raise SystemExit(p.returncode)
v = json.loads(p.stdout)
assert v['read_only'] and len(p.stdout) < 16000
print(json.dumps(v))
