import json,subprocess,sys
from pathlib import Path
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
script=Path(__file__).with_name('mesh_eid_inspect_server.py').read_bytes()
p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=script,capture_output=True,timeout=65)
(STAGE/'mesh-eid-inspect.log').write_bytes(p.stdout+p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr[-1200:].decode(errors='replace'));raise SystemExit(p.returncode)
v=json.loads(p.stdout)
assert v['read_only'] and len(p.stdout)<12000
print(p.stdout.decode(),end='')
