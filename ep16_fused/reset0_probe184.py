import json,pathlib,shlex,subprocess
from transport import find_ssh
PROBE=r'''
import os,json,time,pathlib,importlib.util
ROOT=pathlib.Path(__file__).resolve().parent
def worker(rank):
 def mark(stage):
  with (ROOT/('rank-%02d.jsonl'%rank)).open('a') as f:f.write(json.dumps({'rank':rank,'stage':stage,'time':time.time()})+'\n')
 try:
  mark('start');import torch;mark('torch_imported')
  import torch_npu;mark('torch_npu_imported')
  torch.npu.set_device(rank);mark('device_set')
  torch.set_num_threads(1);mark('threads_set')
  import runpy
  runpy.run_path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/source-v2/tests/elastic/test_dispatch.py');mark('helpers_imported')
  from deep_ep._store import StoreGroup
  os.environ.update(RANK=str(rank),WORLD_SIZE='16',MASTER_ADDR='127.0.0.1',MASTER_PORT='24942')
  mark('store_enter');g=StoreGroup.from_env(timeout=30,standalone=True,namespace='diagnostic');mark('store_ready')
  g.barrier('diagnostic_done');mark('complete')
 except BaseException as e:mark(type(e).__name__+': '+str(e)[:350]);raise
if __name__=='__main__':
 import torch.multiprocessing as mp
 mp.spawn(worker,nprocs=16,join=True)
'''
REMOTE="\nimport json,pathlib,subprocess,shlex,os,signal\nroot=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')\nr=json.loads((root/'test-receipt-attempt3.json').read_text());assert r['status'] in ['FAIL','TIMED_OUT'],'Previous task not terminal'\ncfg=json.loads((root/'prepare-receipt.json').read_text())\nd=root/'store-init-after-reset0-v1';assert not d.exists();d.mkdir()\nprefix='set -e\\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\\n'\nprefix+='export TORCH_DEVICE_BACKEND_AUTOLOAD=0 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1\\nunset RANK WORLD_SIZE LOCAL_RANK PYTHONPATH\\n'\ndef shell(a):return ['bash','--noprofile','--norc','-c',prefix+shlex.join(a)]\nq=subprocess.run(shell(['python3',str(root/'check_npu_status.py'),str(root/'env_list.json'),'--wait-timeout','120','--interval','5']),capture_output=True,text=True,timeout=150)\n(d/'occupancy.json').write_text(q.stdout);assert q.returncode==0,'Devices busy; no diagnostic launched'\nreceipt=d/'reset-receipt.json'\nreceipt.write_text(json.dumps({'status':'STARTED','device':0,'command':['npu-smi','set','-t','reset','-i','0']}))\ntry:\n q=subprocess.run(['npu-smi','set','-t','reset','-i','0'],input='y\\n',capture_output=True,text=True,timeout=120)\nexcept subprocess.TimeoutExpired:\n receipt.write_text(json.dumps({'status':'UNKNOWN_TIMEOUT','device':0}));raise RuntimeError('Reset command timed out; inspect device state before further action')\nreceipt.write_text(json.dumps({'status':'RETURNED','device':0,'exit_code':q.returncode,'output':(q.stdout+q.stderr)[-2000:]}))\nassert q.returncode==0,'Reset failed: '+(q.stdout+q.stderr)[-1600:]\nimport time\nready=False\nfor attempt in range(24):\n q=subprocess.run(['npu-smi','info','-t','health','-i','0'],capture_output=True,text=True,timeout=10)\n if q.returncode==0 and 'Health Status' in q.stdout and ': OK' in q.stdout:ready=True;break\n time.sleep(5)\nassert ready,'Device 0 has not returned healthy; stop after reset'\n(d/'probe.py').write_text(PROBE)\nwith (d/'stdout.log').open('w') as out,(d/'stderr.log').open('w') as err:\n p=subprocess.Popen(shell([cfg['python'],str(d/'probe.py')]),stdout=out,stderr=err,start_new_session=True)\n try:rc=p.wait(timeout=150)\n except subprocess.TimeoutExpired:\n  os.killpg(p.pid,signal.SIGTERM)\n  try:p.wait(timeout=15)\n  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()\n  rc=124\nrows=[]\nfor f in sorted(d.glob('rank-*.jsonl')):rows.append({'file':f.name,'stages':[json.loads(x)['stage'] for x in f.read_text().splitlines()]})\nresult={'host':'90.90.93.184','reset':json.loads(receipt.read_text()),'probe_exit_code':rc,'ranks':rows,'stderr_tail':(d/'stderr.log').read_text(errors='replace')[-1600:]}\n(d/'result.json').write_text(json.dumps(result));print(json.dumps(result,separators=(',',':')))\n"
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input='PROBE='+repr(PROBE)+'\n'+REMOTE,text=True,capture_output=True,timeout=660)
pathlib.Path('store-probe.stdout.log').write_text(p.stdout,encoding='utf-8')
if p.returncode:raise RuntimeError(p.stderr[-1800:])
print(p.stdout.strip())
