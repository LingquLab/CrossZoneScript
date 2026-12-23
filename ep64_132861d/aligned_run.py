"""One bounded attempt. Build once, then gate on confirmed exits and idle cards."""
from pathlib import Path
import json, subprocess, sys
here=Path(__file__).resolve().parent
out=Path('ep64-132861d-adapter-rebuild2')
assert not out.exists(),'aligned build already attempted, inspect receipts first'
build=subprocess.run([sys.executable,str(here/'rebuild_adapter.py')],capture_output=True,timeout=165)
assert out.is_dir(),'missing host build receipt'
(out/'rebuild.stdout').write_bytes(build.stdout)
(out/'rebuild.stderr').write_bytes(build.stderr)
result=json.loads((out/'result.json').read_text(encoding='utf-8'))
assert build.returncode==0 and result['ssh_exit']==0 and len(result['records'])==1, str(result)[:1600]
record=result['records'][0]
assert record['status']=='PASS' and not record['npu_workload_started']
assert record['binaries']['full5_distributed.o']['sha256']=='bdfa68c7a1127d90dde7678de4fa3a6706b60a0a4f43d14773b178f902c22438'
assert record['host_sources']['device_modules_modified'] is False
print(json.dumps({'scope':'CPU host adapter rebuild','record':record}),flush=True)
# Controller bounds its occupancy, SSH supervisors and analysis separately.
import runpy
runpy.run_path(str(here/'run_ep64.py'),run_name='__main__')
