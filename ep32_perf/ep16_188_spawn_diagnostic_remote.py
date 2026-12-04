import pathlib,json,subprocess,shlex,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'BS32';s=json.loads((R/'dispatch-state.json').read_text());assert s['status']=='STOPPED' and s['runs'][-1]['post_idle'] and len(s['runs'])==1
script=R/'spawn-startup-diagnostic.py';assert not script.exists()
script.write_text('''import os,sys,pathlib,traceback
ROOT=pathlib.Path(__file__).parent

def worker(rank):
 f=(ROOT/'BS32'/('spawn-startup-rank%02d.log'%rank)).open('w',buffering=1)
 try:
  f.write('STAGE rank%d start pid%d\\n'%(rank,os.getpid()))
  import torch
  f.write('STAGE torch\\n')
  import torch_npu
  f.write('STAGE torch_npu\\n')
  torch.npu.set_device(rank)
  f.write('STAGE set_device%d\\n'%rank)
  torch.set_num_threads(1)
  import deep_ep
  f.write('STAGE package '+deep_ep.__file__+'\\n')
  from deep_ep._native import require_native
  n=require_native('spawn startup diagnostic')
  f.write('STAGE native '+str(n.low_latency_core_config())+'\\nPASS\\n')
 except BaseException:
  traceback.print_exc(file=f);raise
 finally:f.close()
if __name__=='__main__':
 import torch.multiprocessing as mp
 mp.spawn(worker,nprocs=16,join=True)
 print('SPAWN16_STARTUP_PASS',flush=True)
''')
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);env['PYTHONUNBUFFERED']='1'
checker=R/'check_npu_status.py';p=subprocess.run(['/usr/bin/python3',str(checker),str(R/'env_list.json')],capture_output=True,text=True,timeout=120);(D/'pre-spawn-diagnostic-idle.json').write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use']
with (D/'spawn-diagnostic.stdout').open('wb') as out,(D/'spawn-diagnostic.stderr').open('wb') as err:p=subprocess.run(['timeout','--kill-after=10s','120s','/root/ep8flow/bin/python',str(script)],env=env,cwd=R,stdout=out,stderr=err,timeout=135)
rc=p.returncode;post=subprocess.run(['/usr/bin/python3',str(checker),str(R/'env_list.json')],capture_output=True,text=True,timeout=120);(D/'post-spawn-diagnostic-idle.json').write_text(post.stdout)
o={'status':'STARTUP_DIAGNOSTIC_EXITED','exit':rc,'stdout':(D/'spawn-diagnostic.stdout').read_text(errors='replace')[-1600:],'stderr':(D/'spawn-diagnostic.stderr').read_text(errors='replace')[-1000:],'post_idle_exit':post.returncode,'no_dispatch_kernel':True,'full_BS32_not_replayed':True};(D/'spawn-diagnostic-result.json').write_text(json.dumps(o,indent=2));o['rank_logs']=[{'rank':i,'tail':(D/('spawn-startup-rank%02d.log'%i)).read_text(errors='replace')[-350:] if (D/('spawn-startup-rank%02d.log'%i)).exists() else 'NO_LOG'} for i in range(16)];(D/'spawn-diagnostic-result.json').write_text(json.dumps(o,indent=2));o['rank_logs']=[{'rank':x['rank'],'stage':x['tail'].splitlines()[-1] if x['tail'].splitlines() else 'EMPTY'} for x in o['rank_logs']];print(json.dumps(o,separators=(',',':')))
