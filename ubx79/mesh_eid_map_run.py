import json,subprocess,sys
from pathlib import Path
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=Path(__file__).with_name('mesh_eid_map_server.py').read_bytes(),capture_output=True,timeout=60)
(STAGE/'mesh-eid-map.log').write_bytes(p.stdout+p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr[-1200:].decode(errors='replace'));raise SystemExit(p.returncode)
v=json.loads(p.stdout);assert v['read_only'] and len(p.stdout)<12500
print(p.stdout.decode(),end='')
