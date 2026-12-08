"""Build the compact11 SDK in a new task-private directory on host81."""
import base64,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
cfg=dict(patch_base64=base64.b64encode((HERE/'shmem-compact11.patch').read_bytes()).decode())
code='import sys\nsys.argv=["build",'+repr(json.dumps(cfg))+']\n'+(HERE/'remote_build_sparse_sdk.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=2000)
Path('sparse-sdk-build-host81.stdout.log').write_text(q.stdout)
Path('sparse-sdk-build-host81.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Private SDK build incomplete; inspect saved receipt without replay'
result=json.loads(q.stdout)
assert result['status']=='PASS' and result['sparse_api_exported']
print(json.dumps(result,separators=(',',':')))
