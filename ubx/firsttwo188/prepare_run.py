"""Inspect .188, fetch the pinned sources on green, compile there, and run UBX without HCCL."""
import json
from pathlib import Path
import subprocess
import sys

source=Path(__file__).parent
remote="import json,pathlib,platform,subprocess; p=subprocess.run(['npu-smi','info','-l'],capture_output=True,text=True,timeout=12); print(json.dumps({'architecture':platform.machine(),'versions':[f.read_text(errors='replace')[:1000] for f in pathlib.Path('/usr/local/Ascend').glob('ascend-toolkit/latest/*/ascend_toolkit_install.info')],'npu_list':p.stdout,'npu_list_exit':p.returncode})); assert p.returncode==0"
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','root@90.90.93.188','python3 -'],input=remote.encode(),capture_output=True,timeout=30)
Path('firsttwo188-preflight.stdout.log').write_bytes(p.stdout)
Path('firsttwo188-preflight.stderr.log').write_bytes(p.stderr)
assert p.returncode==0,p.stderr.decode(errors='replace')[-600:]
facts=json.loads(p.stdout.decode())
assert facts['architecture']=='x86_64' and facts['npu_list'].count('NPU ID')==16,'Expected x86_64 and sixteen visible NPUs'
for phase,entry,limit in [('build','prepare.py',1450),('measure','run188.py',810)]:
    p=subprocess.run([sys.executable,str(source/entry)],capture_output=True,timeout=limit)
    Path('firsttwo188-'+phase+'.stdout.log').write_bytes(p.stdout)
    Path('firsttwo188-'+phase+'.stderr.log').write_bytes(p.stderr)
    if p.returncode:
        print(json.dumps({'phase':phase,'exit':p.returncode,'stdout':p.stdout.decode(errors='replace')[-1800:],'stderr':p.stderr.decode(errors='replace')[-1000:],'preflight':facts}))
        raise SystemExit(p.returncode)
    if phase=='measure':
        result=json.loads(p.stdout.decode());result['preflight']=facts;result['hccl_launched']=False
        print(json.dumps(result,separators=(',',':')))
