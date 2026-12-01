# Copyright (c) 2026 TileXR Project.
# Probe imports without allocating tensors, selecting a device, or launching kernels.
import json
import os
from pathlib import Path
import shlex
import subprocess
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT/'env'
CANN = Path('/usr/local/Ascend/cann-9.2.2')
NNAL = Path('/usr/local/Ascend/nnal/atb/set_env.sh')
HAL = Path('/usr/local/Ascend/driver/lib64/driver/libascend_hal.so')
profile = json.loads((ROOT/'deployment-profile-glm52-text-1.json').read_text())
assert profile['status']=='TEXT_PREFILL_DEPENDENCIES_CONFIGURED' and profile['pip_check_exit_code']==0
receipt = ROOT/'engine-imports-1-receipt.json'
assert not receipt.exists(), 'inspect existing import check before replay'
with receipt.open('x') as handle:
    json.dump({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False},handle)
report = {'status':'FAIL','kernel_launch_requested':False,'model_weights_loaded':False,
          'tensor_allocation_requested':False,'device_selection_requested':False,
          'cann_root':str(CANN),'probes':[]}
try:
    assert (CANN/'set_env.sh').is_file() and NNAL.is_file() and HAL.is_file()
    stages = [
        ('torch_npu',"import torch,torch_npu; result.update({'torch':torch.__version__,'torch_npu':torch_npu.__version__})"),
        ('ascend_platform',"import vllm,vllm_ascend; from vllm.platforms import current_platform; result.update({'platform_class':type(current_platform).__name__,'vllm':vllm.__version__}); assert type(current_platform).__name__=='NPUPlatform'"),
        ('glm_model_class',"from vllm.models.deepseek_v32 import GlmMoeDsaForCausalLM; result.update({'model_class':GlmMoeDsaForCausalLM.__name__})")
    ]
    for name,body in stages:
        program = ('import json,traceback\nresult={}\ntry:\n '+body+
                   "\n result['status']='PASS'\nexcept Exception as error:\n result.update({'status':'FAIL','error_class':type(error).__name__,'missing_module':getattr(error,'name',None)})\n traceback.print_exc()\nprint(json.dumps(result))\nraise SystemExit(0 if result['status']=='PASS' else 1)\n")
        probe = ROOT/('engine-import-'+name+'-1.py')
        with probe.open('x') as handle:handle.write(program)
        command = ('source '+shlex.quote(str(CANN/'set_env.sh'))+' >/dev/null 2>&1 && '
                   'source '+shlex.quote(str(NNAL))+' >/dev/null 2>&1 && '
                   'export LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-} && '
                   'export PATH='+shlex.quote(str(ENV/'bin'))+':"$PATH" && '
                   'exec '+shlex.join([str(ENV/'bin/python'),'-I','-B',str(probe)]))
        environment = dict(os.environ)
        environment.update({'TORCH_DEVICE_BACKEND_AUTOLOAD':'0','ARCTIC_INFERENCE_ENABLED':'0'})
        process = subprocess.run(['bash','--noprofile','--norc','-c',command],env=environment,
                                 capture_output=True,text=True,timeout=180)
        (ROOT/('engine-import-'+name+'-1.stdout')).write_text(process.stdout)
        (ROOT/('engine-import-'+name+'-1.stderr')).write_text(process.stderr)
        lines = process.stdout.strip().splitlines()
        item = {'name':name,'exit_code':process.returncode}
        if lines:
            try:item['result']=json.loads(lines[-1])
            except json.JSONDecodeError:item['result']={'status':'UNKNOWN'}
        report['probes'].append(item)
        assert process.returncode==0 and item.get('result',{}).get('status')=='PASS'
    report['status']='ENGINE_IMPORTS_PASSED'
except Exception as error:
    report['error_class']=type(error).__name__
(ROOT/'engine-imports-1.json').write_text(json.dumps(report))
print(json.dumps(report))
raise SystemExit(0 if report['status']=='ENGINE_IMPORTS_PASSED' else 1)
