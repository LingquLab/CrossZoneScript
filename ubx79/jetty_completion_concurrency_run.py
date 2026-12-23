import json,subprocess,sys
from pathlib import Path
from datetime import datetime
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
src=Path(__file__).with_name('jetty_completion_concurrency_server.py').read_bytes()
p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=src,capture_output=True,timeout=100)
log=STAGE/('jetty-completion-concurrency-'+datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
log.write_bytes(p.stdout+p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr[-1800:].decode(errors='replace'))
    raise SystemExit(p.returncode)
v=json.loads(p.stdout)
assert v['read_only'] and len(v['cases'])==4
assert len(p.stdout)<27000
print(p.stdout.decode(),end='')
