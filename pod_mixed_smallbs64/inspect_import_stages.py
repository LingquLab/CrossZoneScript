"""Locate a missing CPU import marker with task-local logging; read saved run progress."""
import json
import status_retry_20261215 as current
from prepare import WORK,jump

PROBE=r'''import json,os,pathlib
print('PYTHON_ENTERED',flush=True)
pathlib.Path(os.environ['ASCEND_PROCESS_LOG_PATH']).mkdir(parents=True,exist_ok=True)
import torch
print('TORCH_IMPORTED',flush=True)
import torch_npu
print('TORCH_NPU_IMPORTED',flush=True)
assert not torch.npu.is_initialized()
print('CPU_IMPORT_COMPLETE',flush=True)
'''

if __name__=='__main__':
 host='''import json,subprocess
argv=['docker','exec','-e','TMPDIR=/dev/shm','-e','ASCEND_PROCESS_LOG_PATH=/dev/shm/megamoe-import-probe-948612e9','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -u -B -c "$1"','cpu-import-probe',PROBE_VALUE]
p=subprocess.run(argv,capture_output=True,text=True,timeout=35)
print(json.dumps(dict(exit_code=p.returncode,stages=[s for s in p.stdout.splitlines() if s in ['PYTHON_ENTERED','TORCH_IMPORTED','TORCH_NPU_IMPORTED','CPU_IMPORT_COMPLETE']],stdout_tail=p.stdout[-1400:],stderr_tail=p.stderr[-1800:])))
'''.replace('PROBE_VALUE',repr(PROBE))
 code='''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,subprocess
def one(host):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=HOST_CODE,capture_output=True,text=True,timeout=45)
 assert p.returncode==0,p.stderr[-900:]
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,['7.248.102.58','7.248.102.64']))
print(json.dumps(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes,device_status_queried=False,test_relaunched=False,task_local_log_directory=True)))
'''.replace('HOST_CODE',repr(host))
 result=dict(import_diagnostics=jump(code,60),campaign=jump(current.source(),20))
 (WORK/'import-stage-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
