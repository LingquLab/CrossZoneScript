import pathlib,json,subprocess,shlex,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'BS32';s=json.loads((R/'dispatch-state.json').read_text());assert s['status']=='STOPPED' and s['runs'][-1]['post_idle'] and len(s['runs'])==1
script=R/'startup-diagnostic.py';assert not script.exists()
script.write_text('''import os,sys,json
print('STAGE python '+sys.executable,flush=True)
import torch
print('STAGE torch '+torch.__version__,flush=True)
import torch_npu
print('STAGE torch_npu '+torch_npu.__version__,flush=True)
torch.npu.set_device(0)
print('STAGE set_device0 PASS',flush=True)
torch.set_num_threads(1)
import deep_ep
print('STAGE deep_ep '+deep_ep.__file__,flush=True)
from deep_ep._native import require_native
n=require_native('startup diagnostic')
print('STAGE native '+str(n.low_latency_core_config()),flush=True)
print('STARTUP_DIAGNOSTIC_PASS',flush=True)
''')
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);env['PYTHONUNBUFFERED']='1'
checker=R/'check_npu_status.py';p=subprocess.run(['/usr/bin/python3',str(checker),str(R/'env_list.json')],capture_output=True,text=True,timeout=120);(D/'pre-init-diagnostic-idle.json').write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use']
with (D/'init-diagnostic.stdout').open('wb') as out,(D/'init-diagnostic.stderr').open('wb') as err:p=subprocess.run(['timeout','--kill-after=10s','60s','/root/ep8flow/bin/python',str(script)],env=env,cwd=R,stdout=out,stderr=err,timeout=75)
rc=p.returncode;post=subprocess.run(['/usr/bin/python3',str(checker),str(R/'env_list.json')],capture_output=True,text=True,timeout=120);(D/'post-init-diagnostic-idle.json').write_text(post.stdout)
o={'status':'STARTUP_DIAGNOSTIC_EXITED','exit':rc,'stdout':(D/'init-diagnostic.stdout').read_text(errors='replace')[-1600:],'stderr':(D/'init-diagnostic.stderr').read_text(errors='replace')[-1000:],'post_idle_exit':post.returncode,'no_dispatch_kernel':True,'full_BS32_not_replayed':True};(D/'init-diagnostic-result.json').write_text(json.dumps(o,indent=2));print(json.dumps(o,separators=(',',':')))
