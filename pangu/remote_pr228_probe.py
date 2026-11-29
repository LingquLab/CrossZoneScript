"""Run the native-clock integration case in the private install and retain compact evidence."""
import datetime
import hashlib
import json
import os
import pathlib
import re
import shlex
import signal
import socket
import subprocess
import sys
import tarfile

commit='deebdd77e64624c16719b6745fce90d7e8b6ba04'
root=pathlib.Path.home()/'work/pangu_pr228_clock/ma-2'/commit
source=root/'TileXR'
prefix=root/'install'
adapter=source
adapter_commit=commit
run_dir=root/('probe-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
run_dir.mkdir()
for port in [29680,29681]:
 with socket.socket() as sock: sock.bind(('127.0.0.1',port))
compat=pathlib.Path.home()/'work/pangu_sophon_pytorch/ma-2/validated-gqa/runtime'
script='set -e\nsource '+shlex.quote(str(source/'scripts/common_env.sh'))+'\n'
settings={'TILEXR_COMM_ID':'127.0.0.1:29680','TILEXR_CLOCK_TRANSPORT':'mte','TILEXR_CLOCK_DRIFT_WINDOW_US':'1000000',
          'PYTHONPATH':str(compat)+':'+str(adapter/'integrations/clock_torch')+':'+str(adapter/'integrations/straggler_torch')+':'+os.environ.get('PYTHONPATH',''),
          'TILEXR_DIAGNOSTICS_LIB':str(prefix/'lib64/libtilexr-diagnostics.so'),
          'LD_LIBRARY_PATH':str(prefix/'lib64')+':'+os.environ.get('LD_LIBRARY_PATH',''),
          'ASCEND_RT_VISIBLE_DEVICES':'0,1,2,3,4,5,6,7','OMP_NUM_THREADS':'1'}
for name,value in settings.items(): script+='export '+name+'='+shlex.quote(value)+'\n'
script+='exec torchrun --standalone --nnodes=1 --nproc_per_node=8 '+shlex.quote(str(adapter/'tests/diagnostics/integration/test_clock_tick_pacer.py'))+' '+shlex.quote(str(run_dir))+'\n'
log=run_dir/'probe.log'
timed_out=False
with log.open('wb') as stream:
 process=subprocess.Popen(['bash','-c',script],stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
 try: code=process.wait(timeout=180)
 except subprocess.TimeoutExpired:
  timed_out=True
  os.killpg(process.pid,signal.SIGTERM)
  try: code=process.wait(timeout=20)
  except subprocess.TimeoutExpired:
   os.killpg(process.pid,signal.SIGKILL)
   code=process.wait(timeout=15)
lines=log.read_text(errors='replace').splitlines()
traces=[json.loads(p.read_text()) for p in sorted(run_dir.glob('clock-rank*.json'))]
result={'exit_code':code,'timed_out':timed_out,'run_directory':str(run_dir),'log':str(log),'native_commit':commit,'adapter_commit':adapter_commit,
        'trace_count':len(traces),'record_counts':[len(t['records']) for t in traces]}
if len(traces)==8:
 targets=[[r['target_reference_cycle'] for r in t['records']] for t in traces]
 result['same_targets']=all(t==targets[0] for t in targets)
 result['all_wakes_at_or_after_target']=all(r['wake_delta_cycles']>=0 for t in traces for r in t['records'])
 result['device_statuses']=sorted({r['status'] for t in traces for r in t['records']})
 result['public_api']=all(t['api']=='tilexr_clock.sleep_until_tick' for t in traces)
else:
 result['same_targets']=False
pass_marker=any('"status": "PASS"' in line and '"hccl_correct": true' in line for line in lines)
result['hccl_correct']=pass_marker
result['closed_ranks']=sorted({int(rank) for rank in re.findall(r'TICK_PACER_CLOSED rank=(\d+)', '\n'.join(lines))})
passed=code==0 and not timed_out and len(traces)==8 and result['same_targets'] and result['record_counts']==[3]*8 and result['device_statuses']==[0] and result['public_api'] and pass_marker and result['closed_ranks']==list(range(8))
result['status']='PASS' if passed else 'FAIL'
if not passed: result['tail']=[line[:1400] for line in lines[-55:]]
(run_dir/'result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
if not passed: sys.exit(1)
