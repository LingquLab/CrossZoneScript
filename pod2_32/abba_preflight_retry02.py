"""Bounded, observable device initialization before the unchanged ABBA kernel."""
import json
from pathlib import Path
import shlex

import controller as transport

CHECK = '''import json,time
started=time.monotonic()
def report(stage,**fields):
 print(json.dumps(dict(stage=stage,elapsed_s=round(time.monotonic()-started,3),**fields)),flush=True)
report('ABBA_PREFLIGHT_IMPORT_BEGIN')
import torch,torch_npu
report('ABBA_PREFLIGHT_IMPORT_DONE')
for device in range(8):
 report('ABBA_PREFLIGHT_DEVICE_BEGIN',device=device)
 torch.npu.set_device(device)
 torch.npu.synchronize()
 report('ABBA_PREFLIGHT_DEVICE_DONE',device=device)
report('ABBA_PREFLIGHT_OK',devices=8)
'''


def preflight(node, *, recipe, report):
    verify = "import hashlib,json,pathlib;p=pathlib.Path("+repr(str(recipe))+");plan=json.loads((p/'benchmark-plan.json').read_text());assert all(hashlib.sha256((p/name).read_bytes()).hexdigest()==digest for name,digest in plan['generated'].items())"
    program='set -eo pipefail\nsource '+shlex.quote(str(recipe/'run-env.sh'))+'\n'
    program+='python3 -u -c '+shlex.quote(CHECK)+'\n'
    command='set -e\npython3 -c '+shlex.quote(verify)+'\n'
    command+=shlex.join(['timeout','-k','20s','240s','bash',str(recipe/'run-image-pushonly1217.sh'),'/bin/bash','-c',program])
    code,out,err=transport.remote(node,command,timeout=275)
    destination=report/f'device-preflight-retry02-node{node}.log'
    assert not destination.exists(), 'PREFLIGHT_ATTEMPT_NOT_REPLAYED'
    destination.write_text(out+'\n'+err)
    rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
    stages=[row for row in rows if row.get('stage','').startswith('ABBA_PREFLIGHT_')]
    cleanups=[row['image_cleanup'] for row in rows if 'image_cleanup' in row]
    passed=code==0 and any(row.get('stage')=='ABBA_PREFLIGHT_OK' for row in stages)
    passed=passed and len(cleanups)==1 and cleanups[0]['after']==0 and not cleanups[0].get('lazy_detached',0) and not cleanups[0].get('retain_directory',False)
    errors=[line[:250] for line in (out+'\n'+err).splitlines() if any(word in line for word in ('RuntimeError:','Error:','507033'))][:4]
    return dict(node=node,status='PASS' if passed else 'FAIL',exit_code=code,
        completed_devices=sum(row.get('stage')=='ABBA_PREFLIGHT_DEVICE_DONE' for row in stages),
        last_stage=stages[-1] if stages else None,errors=errors,
        cleanup=[{key:row.get(key) for key in ('after','lazy_detached','retain_directory','deferred_directory')} for row in cleanups])
