"""Run two bounded, private GQA smoke modes with shared offline fixtures and isolated logs."""
import datetime
import json
import math
import os
import pathlib
import re
import shlex
import signal
import subprocess
import sys
import time

commit=sys.argv[1]
assert commit=='da39297137e81be147aa340584c98da7bb66b9d3'
work=pathlib.Path.home()/'work'
repo=work/'pangu_sophon_pytorch/ma-2'/commit
assert json.loads((repo/'.cross-zone-deployment.json').read_text())['commit']==commit
base=work/'pangu_sophon_pytorch/ma-2/d5bd79bec165945073f96e3518da5d995e0ae706'
profile=repo.parent/'validated-gqa'
native=work/'pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04'
adapter_commit='deebdd77e64624c16719b6745fce90d7e8b6ba04'
adapter=native/'TileXR/integrations/straggler_torch'
public_api=native/'TileXR/integrations/clock_torch'
assert (adapter/'tilexr_interval.py').is_file()
root=native/('model-profile-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
root.mkdir()
results=[]
for mode in ('barrier','clock'):
 idle=subprocess.run([sys.executable,str(profile/'check_idle.py')],capture_output=True,text=True,timeout=25)
 assert idle.returncode==0, 'Devices not confirmed idle before '+mode
 run_dir=root/mode
 run_dir.mkdir()
 body=(profile/'run_farescale_gqa_offline.sh').read_text()
 assert str(base) in body
 body=body.replace(str(base),str(repo))
 body,count=re.subn(r'--train-samples\s+8\b','--train-samples 16',body)
 assert count==1
 profiler_flags='--profile --profile-with-cpu --profile-level level0 --profile-export-type text --profile-step-start 1 --profile-step-end 3 --profile-ranks 0 1 2 3 4 5 6 7 '
 anchor='--tokenizer-type PretrainedFromHF'
 assert body.count(anchor)==1
 body=body.replace(anchor,profiler_flags+anchor)
 body,count=re.subn(r'(?m)^profile_dir=.*$',lambda m:'profile_dir='+shlex.quote(str(profile)),body)
 assert count==1
 body,count=re.subn(r'(?m)^run_log=.*$',lambda m:'run_log='+shlex.quote(str(run_dir)),body)
 assert count==1
 prefix='set -eo pipefail\nsource '+shlex.quote(str(native/'TileXR/scripts/common_env.sh'))+'\n'
 settings={'PANGU_TILEXR_TICK':'1' if mode=='clock' else '0',
  'PANGU_PROFILE_OUTPUT_DIR':str(run_dir/'profiler'),'TILEXR_CLOCK_OUTPUT_DIR':str(run_dir/'clock'),'TILEXR_CLOCK_PERIOD_NS':'3000000000',
  'TILEXR_CLOCK_GUARD_NS':'100000000','TILEXR_CLOCK_TRANSPORT':'mte','TILEXR_CLOCK_DRIFT_WINDOW_US':'1000000',
  'TILEXR_COMM_ID':'127.0.0.1:29680',
  'TILEXR_DIAGNOSTICS_LIB':str(native/'install/lib64/libtilexr-diagnostics.so')}
 for name,value in settings.items(): prefix+='export '+name+'='+shlex.quote(value)+'\n'
 prefix+='export PYTHONPATH='+shlex.quote(str(public_api))+':'+shlex.quote(str(adapter))+':${PYTHONPATH:-}\n'
 prefix+='export LD_LIBRARY_PATH='+shlex.quote(str(native/'install/lib64'))+':${LD_LIBRARY_PATH:-}\n'
 wrapper=run_dir/'run.sh'
 wrapper.write_text(prefix+body)
 wrapper.chmod(0o700)
 syntax=subprocess.run(['bash','-n',str(wrapper)],capture_output=True,timeout=10)
 assert syntax.returncode==0
 started=time.monotonic()
 timed_out=False
 termination_confirmed=True
 log=run_dir/'supervisor.log'
 with log.open('wb') as out:
  process=subprocess.Popen(['bash',str(wrapper)],cwd=repo,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
  try: code=process.wait(timeout=720)
  except subprocess.TimeoutExpired:
   timed_out=True
   os.killpg(process.pid,signal.SIGTERM)
   try: code=process.wait(timeout=20)
   except subprocess.TimeoutExpired:
    os.killpg(process.pid,signal.SIGKILL)
    code=process.wait(timeout=15)
  try:
   os.killpg(process.pid,0)
   os.killpg(process.pid,signal.SIGTERM)
   termination_confirmed=False
  except ProcessLookupError: pass
 wall=time.monotonic()-started
 lines=log.read_text(errors='replace').splitlines()
 iterations=[]
 for line in lines:
  match=re.search(r'\biteration\s+(\d+)\s*/\s*(\d+)\s*\|',line)
  if not match: continue
  losses={name.strip():float(value) for name,value in re.findall(r'(?:^|\|)\s*([^|:]*\bloss)\s*:\s*([+\-\d.Ee]+)',line)}
  grad=re.search(r'\bgrad norm:\s*([+\-\d.Ee]+)',line)
  iterations.append({'iteration':int(match.group(1)),'losses':losses,
                     'grad_norm':float(grad.group(1)) if grad else None})
 traces=[json.loads(p.read_text()) for p in sorted((run_dir/'clock').glob('clock-rank*.json'))]
 trace_ok=not traces
 trace_summary=[]
 if mode=='clock':
  trace_ok=len(traces)==8 and sorted(t['rank'] for t in traces)==list(range(8))
  targets=[[r['target_reference_cycle'] for r in t['records']] for t in traces]
  trace_ok=trace_ok and all(len(t)==4 and t==targets[0] for t in targets)
  trace_ok=trace_ok and all([r['step'] for r in t['records']]==[1,2,3,4] for t in traces)
  trace_ok=trace_ok and all(r['status']==0 and r['wake_delta_cycles']>=0 for t in traces for r in t['records'])
  trace_ok=trace_ok and all(t['api']=='tilexr_clock.sleep_until_tick' for t in traces)
  trace_summary=[{'rank':t['rank'],'period_ns':t['period_ns'],'guard_ns':t['guard_ns'],'api':t['api'],'calibration_rounds':t['calibration_rounds'],
                  'records':t['records']} for t in traces]
 finite=len(iterations)==4 and {i['iteration'] for i in iterations}=={1,2,3,4}
 finite=finite and all(i['losses'] and all(math.isfinite(v) for v in i['losses'].values())
                      and i['grad_norm'] is not None and math.isfinite(i['grad_norm']) for i in iterations)
 profile_files=sorted((run_dir/'profiler').rglob('trace_view.json'))
 profile_inventory=[{'path':str(p),'bytes':p.stat().st_size} for p in profile_files]
 passed=code==0 and not timed_out and termination_confirmed and finite and trace_ok and len(profile_files)==8
 result={'mode':mode,'status':'PASS' if passed else 'FAIL','source_commit':commit,
  'adapter_commit':adapter_commit,'native_commit':native.name,'run_directory':str(run_dir),'launcher':str(wrapper),
  'profile_traces':profile_inventory,'exit_code':code,'timed_out':timed_out,'termination_confirmed':termination_confirmed,
  'end_to_end_wall_seconds':wall,'iterations':iterations,'trace_count':len(traces),'traces':trace_summary,
  'context':{'devices':list(range(8)),'sequence_length':32768,'layers':6,'tp':2,'cp':2,'pp':2,'vpp':2,
   'global_batch_size':4,'train_samples':16,'synthetic_record_tokens':32769,'precision':'same validated example',
   'profiling':{'all_ranks':True,'level':'level0','record_shapes':False,'memory':False,'stack':False,'skip_first':1,'warmup':1,'active':2},
   'clock_period_ns':3000000000,'clock_guard_ns':100000000,'transport':'mte','formal_benchmark':False}}
 if not passed:
  result['errors']=[s[:1500] for s in lines if re.search(r'Traceback|Error:|failed with status|AssertionError',s)][-12:]
 (run_dir/'result.json').write_text(json.dumps(result,indent=2))
 results.append(result)
 (root/'result.json').write_text(json.dumps({'runs':results},indent=2))
 if not passed:
  print(json.dumps({'root':str(root),'runs':results}))
  sys.exit(1)
print(json.dumps({'root':str(root),'runs':results,'public_environment_modified':False}))
