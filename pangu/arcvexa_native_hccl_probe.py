"""在相同双机 16 卡上做一次原生 HCCL AllGather，记录实际加载库；不调用 ArcVexa 或 MC2 API。"""
import argparse
import base64
import concurrent.futures
from datetime import datetime, timezone
import json
from pathlib import Path
import shlex
import subprocess
import time
import uuid

import arcvexa_mc2_16p as smoke

RANK_SOURCE = r'''
import argparse,ctypes,json,os,pathlib,resource,signal,socket,time
from datetime import timedelta
parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
rank=int(os.environ['RANK']);local=int(os.environ['LOCAL_RANK']);world=int(os.environ['WORLD_SIZE'])
out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True);target=out/('native-rank-'+str(rank)+'.json')
result={'rank':rank,'local_rank':local,'world_size':world,'pid':os.getpid(),'hostname':socket.gethostname(),
 'uid':os.getuid(),'status':'failed','cleanup':'unconfirmed','memlock':list(resource.getrlimit(resource.RLIMIT_MEMLOCK))}
dist=None
def write():
 temp=target.with_suffix('.tmp');temp.write_text(json.dumps(result,indent=2));temp.replace(target)
def interrupted(signum,frame):raise RuntimeError('probe interrupted by signal '+str(signum))
for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,interrupted)
write()
try:
 import torch,torch_npu
 dist=torch.distributed
 torch.npu.set_device(local)
 result['versions']={'torch':str(torch.__version__),'torch_npu':str(torch_npu.__version__)}
 result['env']={n:os.environ.get(n) for n in ('HCCL_SOCKET_IFNAME','HCCL_OP_EXPANSION_MODE','HCCL_CONNECT_TIMEOUT','HCCL_EXEC_TIMEOUT','ASCEND_LAUNCH_BLOCKING','RANK_SIZE','NODE_COUNT','NODE_RANK')}
 result['memlock_at_collective']=list(resource.getrlimit(resource.RLIMIT_MEMLOCK))
 dist.init_process_group('hccl',timeout=timedelta(seconds=120))
 value=torch.tensor([rank],dtype=torch.int64,device='npu:'+str(local))
 received=[torch.empty_like(value) for _ in range(world)]
 dist.all_gather(received,value);torch.npu.synchronize()
 actual=[int(t.item()) for t in received]
 result['received']=actual
 assert actual==list(range(world)),'AllGather values mismatch'
 result['status']='passed'
except Exception as e:result['error']=type(e).__name__+': '+str(e)
finally:
 result['locked_memory']=[s for s in pathlib.Path('/proc/self/status').read_text().splitlines() if s.startswith('VmLck:')]
 result['loaded_communication_libraries']=sorted({s.rsplit(None,1)[-1] for s in pathlib.Path('/proc/self/maps').read_text().splitlines()
    if '.so' in s and any(t in s.lower() for t in ('hccl','hcomm','roce','ibverbs','hns','hrn','urma','ascend_hal'))})[:40]
 result['global_verbs_symbols']={n:hasattr(ctypes.CDLL(None),n) for n in ('ibv_open_device','ibv_create_cq','ibv_create_comp_channel')}
 write()
 try:
  if dist is not None and dist.is_initialized():dist.destroy_process_group()
  result['cleanup']='completed'
 except Exception as e:result.update(cleanup='failed',cleanup_error=type(e).__name__+': '+str(e))
 write()
 print('NATIVE_HCCL_RANK '+json.dumps({'rank':rank,'status':result['status'],'cleanup':result['cleanup']}),flush=True)
raise SystemExit(0 if result['status']=='passed' and result['cleanup']=='completed' else 1)
'''


def launch(host,index,worker,script,output,log):
    cmd=['timeout','--signal=TERM','--kill-after=10','180',worker,'-m','torch.distributed.run',
         '--nnodes','2','--node-rank',str(index),'--nproc-per-node','8','--master-addr',smoke.ADDRESSES[0],
         '--master-port','29691',script,'--output',output]
    setup='source '+smoke.CANN+'/set_env.sh >/dev/null 2>&1 && '
    env={'HCCL_SOCKET_IFNAME':'ens0f0','HCCL_OP_EXPANSION_MODE':'AIV','HCCL_CONNECT_TIMEOUT':'120',
         'HCCL_EXEC_TIMEOUT':'45','ASCEND_LAUNCH_BLOCKING':'1'}
    setup+=' '.join(k+'='+shlex.quote(v) for k,v in env.items())+' '+shlex.join(cmd)
    command='bash -lc '+shlex.quote(setup)
    with log.open('wb') as stream:
        try:
            p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',host,command],
                             stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,timeout=210)
            return {'host':host,'exit_code':p.returncode}
        except subprocess.TimeoutExpired:
            return {'host':host,'error':'ssh_supervision_timeout'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge JSON 参数文件，支持 memlock_bytes')
    parser.add_argument('--memlock-bytes',type=int,default=None,
                        help='仅提升本次 Worker 及子进程的 memlock；默认不调整，显式范围为 64 MiB 以上至 1 GiB')
    args=parser.parse_args()
    requested=args.memlock_bytes
    if args.args_file:
        fields=json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(fields,dict) and not set(fields)-{'memlock_bytes'},'Unsupported native probe arguments'
        requested=fields.get('memlock_bytes',requested)
    assert requested is None or (type(requested) is int and 67108864<requested<=1073741824),'Invalid requested memlock'
    identity='native-hccl-16p-'+(('ml'+str(requested)+'-') if requested else '')+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-')+uuid.uuid4().hex[:8]
    job=smoke.PC_ROOT/'run/experiments'/identity;job.mkdir(parents=True,exist_ok=False)
    smoke.CAPTURE_DIR=job/'ssh-captures';smoke.CAPTURE_DIR.mkdir()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        before=list(pool.map(lambda h:smoke.remote(h,smoke.PREFLIGHT,activate=True),smoke.HOSTS))
    result={'job_id':identity,'job_directory':str(job),'independent_native_hccl':True,'mc2_called':False,
            'world_size':16,'dtype':'int64','elements_per_rank':1,'collective_calls':1,
            'launch_attempted':False,'requested_memlock_bytes':requested,'preflight':dict(zip(smoke.HOSTS,before))}
    if not all(x.get('ready') for x in before) or len({x.get('boot_id') for x in before})!=2:
        result['reason']='preflight_not_ready_or_hosts_not_distinct'
        (job/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return
    if requested is not None:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            values=list(pool.map(lambda h:smoke.check_scoped_memlock(h,requested),smoke.HOSTS))
        result['scoped_memlock_permission']=dict(zip(smoke.HOSTS,values))
        if not all(v.get('ready') for v in values):
            result['reason']='scoped_memlock_change_not_available'
            (job/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return
    root=smoke.REMOTE_ROOT+'/run/scripts/'+identity
    output=smoke.REMOTE_ROOT+'/run/experiments/'+identity
    worker=root+'/locked_python';script=root+'/native_hccl.py'
    payloads={'locked_python':base64.b64encode(smoke.locked_worker_source(requested).encode()).decode(),
              'native_hccl.py':base64.b64encode(RANK_SOURCE.encode()).decode()}
    setup='import base64,json,pathlib\nr=pathlib.Path('+repr(root)+')\nr.mkdir(parents=True,exist_ok=False)\npayloads='+repr(payloads)+'\nfor name,value in payloads.items():\n p=r/name;p.write_bytes(base64.b64decode(value));p.chmod(0o700)\nprint("ARCVEXA_REMOTE_RESULT "+json.dumps({"ready":True}))\n'
    installed={h:smoke.remote(h,setup) for h in smoke.HOSTS};result['setup']=installed
    if not all(x.get('ready') for x in installed.values()):
        result['reason']='setup_failed'
        (job/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return
    result['launch_attempted']=True
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(launch,h,i,worker,script,output,job/(h+'.log')) for i,h in enumerate(smoke.HOSTS)]
        result['nodes']=[f.result() for f in futures]
    collect='''import json,pathlib
r=pathlib.Path(OUTPUT)
records=[]
for p in sorted(r.glob('native-rank-*.json')):
 x=json.loads(p.read_text())
 if isinstance(x.get('error'),str):x['error']=x['error'][:1800]
 if isinstance(x.get('cleanup_error'),str):x['cleanup_error']=x['cleanup_error'][:500]
 if x.get('rank') not in (0,8):
  if isinstance(x.get('error'),str):x['error']=x['error'][:800]
  x.pop('loaded_communication_libraries',None);x.pop('global_verbs_symbols',None);x.pop('env',None)
 records.append(x)
print('ARCVEXA_REMOTE_RESULT '+json.dumps({'records':records}))
'''
    result['native_results']={h:smoke.remote(h,'OUTPUT='+repr(output)+'\n'+collect) for h in smoke.HOSTS}
    records=[r for v in result['native_results'].values() for r in v.get('records',[])]
    result['allgather_passed']=len(records)==16 and all(r['status']=='passed' and r['cleanup']=='completed' for r in records)
    result['requested_memlock_observed']=(len(records)==16 and all(smoke.memlock_matches(r.get('memlock_at_collective'),requested) for r in records)) if requested is not None else None
    result['all_rank_cleanup_recorded']=len(records)==16 and all(r['cleanup']=='completed' for r in records)
    post=smoke.OCCUPANCY+'\nprint("ARCVEXA_REMOTE_RESULT "+json.dumps(occupancy()))\n'
    result['occupancy_after']={h:smoke.remote(h,post) for h in smoke.HOSTS}
    (job/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert len(json.dumps(result).encode())<60000
    print(json.dumps(result))


if __name__=='__main__':
    main()
