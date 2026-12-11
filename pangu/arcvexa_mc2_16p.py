"""在绿区宿主机 ma-0/ma-1 运行受占用检查和锁保护的 ArcVexa MC2 dispatch 小例。"""
import argparse
import base64
import concurrent.futures
import contextlib
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time
import uuid

HOSTS = ('ma-0', 'ma-1')
ADDRESSES = ('4.30.117.85', '4.30.36.90')
SOURCE = '1003a6212d0445e991863caf7984d6c02bb4f974'
PC_ROOT = Path('D:/cross_zone/ArcVexa')
REMOTE_ROOT = '/home/c00996840/ai/ArcVexa'
PYTHON = '/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3'
CANN = '/usr/local/Ascend/cann-9.2.2'
MASTER_PORT = 29671
REMOTE_MARKER = 'ARCVEXA_REMOTE_RESULT '
CAPTURE_DIR = None

OCCUPANCY = r'''
import json,os,pathlib,re,socket,subprocess,sys
def occupancy():
 p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
 empty=set(map(int,re.findall(r'No running processes found in NPU\s+(\d+)',p.stdout,re.I)))
 occupied={i:[] for i in range(8)}
 for line in p.stdout.splitlines():
  match=re.match(r'^\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*[^|]+\|',line)
  if match and int(match[1]) in occupied:occupied[int(match[1])].append(int(match[2]))
 devices=[{'device':i,'state':'busy' if occupied[i] else 'idle' if i in empty else 'unknown','pids':occupied[i]} for i in range(8)]
 return {'query_exit':p.returncode,'devices':devices,'all_idle':p.returncode==0 and all(d['state']=='idle' for d in devices),
         'bounded_raw':p.stdout[-1800:] if p.returncode or not all(d['state']=='idle' for d in devices) else None}
'''

PREFLIGHT = OCCUPANCY + r'''
import fcntl,time
root=pathlib.Path('/home/c00996840/ai/ArcVexa')
e={'hostname':socket.gethostname(),'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'occupancy':occupancy()}
e['source_commit']=(root/'.arcvexa/deployed-commit').read_text().strip()
active=[];deadline=time.monotonic()+3;complete=True
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 if time.monotonic()>deadline:complete=False;break
 try:
  if p.stat().st_uid!=os.getuid():continue
  args=(p/'cmdline').read_bytes().replace(b'\0',b' ')
  if str(root).encode() in args and (b'_operator' in args or b'_worker' in args):active.append(int(p.name))
 except (OSError,ValueError):pass
held=[];locks_free=True
try:
 for i in range(8):
  path=pathlib.Path('/tmp/shmem-benchmark-npu-locks')/('npu-'+str(i)+'.lock')
  if not path.exists():continue
  fd=os.open(path,os.O_RDONLY);held.append(fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
except (OSError,BlockingIOError):locks_free=False
finally:
 for fd in held:os.close(fd)
e['prior_process_recovery']={'matching_active_pids':active,'scan_completed':complete,'all_device_locks_available':locks_free}
try:
 import torch,torch_npu
 e.update(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),python=sys.executable,
          dispatch_api=callable(getattr(torch_npu,'npu_moe_distribute_dispatch_v2',None)),
          combine_api=callable(getattr(torch_npu,'npu_moe_distribute_combine_v2',None)))
except Exception as x:e['import_error']=type(x).__name__+': '+str(x)[:600]
e['ready']=complete and not active and locks_free and e['occupancy']['all_idle'] and e.get('dispatch_api',False) and e.get('combine_api',False) and e['source_commit']=='1003a6212d0445e991863caf7984d6c02bb4f974'
print()
print('ARCVEXA_REMOTE_RESULT '+json.dumps(e))
'''

LOCKED_WORKER = '#!' + PYTHON + '\n' + OCCUPANCY + r'''
import fcntl
held=[]
lock_root=pathlib.Path('/tmp/shmem-benchmark-npu-locks');lock_root.mkdir(exist_ok=True)
for device in range(8):
 fd=os.open(lock_root/('npu-'+str(device)+'.lock'),os.O_RDWR|os.O_CREAT,0o600)
 fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);os.set_inheritable(fd,True);held.append(fd)
state=occupancy()
print('ARCVEXA_LOCK_GATE '+json.dumps(state),flush=True)
if not state['all_idle']:raise SystemExit(42)
# exec 保留显式可继承的锁 fd；ArcVexa Worker 退出后由内核释放。
os.execv('/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3',
         ['/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3',*sys.argv[1:]])
'''


MEMLOCK_CHANGE = '''import resource
def change_process_memlock(target):
 before=resource.getrlimit(resource.RLIMIT_MEMLOCK)
 result={'before':list(before),'uid':os.getuid(),'change_exit':0,'change_error':''}
 try:
  if before[1]==resource.RLIM_INFINITY or before[1]>=target:
   result['method']='setrlimit_soft'
   resource.setrlimit(resource.RLIMIT_MEMLOCK,(target,before[1]))
  else:
   result['method']='sudo_prlimit'
   p=subprocess.run(['sudo','-n','/usr/bin/prlimit','--pid',str(os.getpid()),'--memlock='+str(target)+':'+str(target)],capture_output=True,text=True,timeout=6)
   result.update(change_exit=p.returncode,change_error=p.stderr[-600:])
 except (OSError,ValueError,subprocess.SubprocessError) as e:
  result.update(change_exit=1,change_error=type(e).__name__+': '+str(e)[:500])
 after=resource.getrlimit(resource.RLIMIT_MEMLOCK)
 result['after']=list(after)
 result['ready']=result['change_exit']==0 and after[0]==target and (after[1]==resource.RLIM_INFINITY or after[1]>=target)
 return result
'''


def memlock_matches(limits, requested):
    return (isinstance(limits, (list, tuple)) and len(limits)==2 and
            limits[0]==requested and (limits[1]==-1 or limits[1]>=requested))


def locked_worker_source(memlock_bytes=None):
    """默认保持原限额；显式指定时只提升本次 Worker 及其子进程的限额。"""
    if memlock_bytes is None:
        return LOCKED_WORKER
    assert type(memlock_bytes) is int and 67108864 < memlock_bytes <= 1073741824, 'Requested memlock outside bounded test range'
    code = MEMLOCK_CHANGE + '''change=change_process_memlock(__REQUESTED_BYTES__)
print('ARCVEXA_PROCESS_MEMLOCK '+json.dumps(change),flush=True)
if not change['ready']:
 print('Scoped memlock change failed: '+change['change_error'],file=sys.stderr);raise SystemExit(43)
'''.replace('__REQUESTED_BYTES__', str(memlock_bytes))
    return LOCKED_WORKER.replace('os.execv(',code+'\nos.execv(',1)


def check_scoped_memlock(host, memlock_bytes):
    """在短命自有进程中核对提升/恢复能力；不分配锁页或创建通信资源。"""
    assert type(memlock_bytes) is int and 67108864 < memlock_bytes <= 1073741824
    source = 'import json,os,subprocess\n' + MEMLOCK_CHANGE + '''
target=__REQUESTED_BYTES__
original=resource.getrlimit(resource.RLIMIT_MEMLOCK)
result={'uid':os.getuid(),'original':list(original),'requested':target,'ready':False}
try:
 change=change_process_memlock(target)
 result.update(change_exit=change['change_exit'],change_error=change['change_error'],method=change['method'],changed=change['after'])
finally:
 if resource.getrlimit(resource.RLIMIT_MEMLOCK)!=original:resource.setrlimit(resource.RLIMIT_MEMLOCK,original)
 result['restored']=list(resource.getrlimit(resource.RLIMIT_MEMLOCK))
result['ready']=change['ready'] and result['restored']==list(original)
print('ARCVEXA_REMOTE_RESULT '+json.dumps(result))
'''.replace('__REQUESTED_BYTES__', str(memlock_bytes))
    return remote(host,source,timeout=20)


def remote(host, source, timeout=40, activate=False):
    command = 'python3 -'
    if activate:
        command = 'bash -lc ' + shlex.quote('source ' + CANN + '/set_env.sh >/dev/null 2>&1 && ' + PYTHON + ' -')
    try:
        p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', host, command],
                           input=source.encode(), capture_output=True, timeout=timeout)
        captures = {}
        if CAPTURE_DIR is not None:
            name = host + '-' + hashlib.sha256(source.encode()).hexdigest()[:12]
            for kind, raw in (('stdout',p.stdout),('stderr',p.stderr)):
                path = CAPTURE_DIR / (name + '.' + kind + '.log')
                path.write_bytes(raw)
                captures[kind] = str(path)
        if p.returncode:
            return {'exit_code': p.returncode, 'captures': captures,
                    'error_tail': p.stderr.decode('utf-8','replace')[-1400:]}
        text = p.stdout.decode('utf-8','strict')
        rows = [line[len(REMOTE_MARKER):] for line in text.splitlines() if line.startswith(REMOTE_MARKER)]
        if len(rows) != 1:
            return {'error':'expected_one_marked_result','marked_results':len(rows),'captures':captures}
        result = json.loads(rows[0])
        result['stdout_noise_lines'] = sum(bool(line.strip()) and not line.startswith(REMOTE_MARKER) for line in text.splitlines())
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return {'error': type(e).__name__ + ': ' + str(e)[:300]}


def network_check():
    server = '''import json,socket
with socket.socket() as s:
 s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
 s.bind(("4.30.117.85",29672));s.listen(1);s.settimeout(12)
 c,a=s.accept()
 with c:
  c.settimeout(5);assert c.recv(64)==b"arcvexa-mc2-preflight";c.sendall(b"ok")
print('ARCVEXA_REMOTE_RESULT '+json.dumps({"ready":True,"peer":a[0]}))
'''
    client = '''import json,socket,time
deadline=time.monotonic()+7
while True:
 try:
  with socket.create_connection(("4.30.117.85",29672),timeout=3) as s:
   s.sendall(b"arcvexa-mc2-preflight");assert s.recv(16)==b"ok"
  break
 except OSError:
  if time.monotonic()>deadline:raise
  time.sleep(0.25)
print('ARCVEXA_REMOTE_RESULT '+json.dumps({"ready":True}))
'''
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(remote, HOSTS[0], server, 25)
        time.sleep(0.8)
        peer = remote(HOSTS[1], client, timeout=20)
        listener = pending.result()
    return {'server': listener, 'client': peer, 'ready': listener.get('ready',False) and peer.get('ready',False)}


def case_definition(wrapper, hccl_mode=None):
    env = {'ARCVEXA_MC2_PYTHON': PYTHON, 'ARCVEXA_COMMON_PYTHON': PYTHON,
           'ARCVEXA_MC2_CANN_HOME': CANN, 'HCCL_SOCKET_IFNAME': 'ens0f0',
           'HCCL_CONNECT_TIMEOUT': '120', 'HCCL_EXEC_TIMEOUT': '45'}
    if hccl_mode is not None:
        env['HCCL_OP_EXPANSION_MODE']=hccl_mode
    return {'name': 'mc2-dispatch-16p-bf16-balanced', 'workload': 'mc2', 'operation': 'dispatch', 'mode': 'api',
            'timeout': 180, 'hosts': [{'ssh': h, 'address': a, 'root': REMOTE_ROOT, 'python': wrapper, 'env': dict(env)}
                                     for h,a in zip(HOSTS,ADDRESSES)],
            'input': {'source':'synthetic','tokens_per_rank':64,'hidden_size':7168,'num_experts':64,
                      'topk':2,'dtype':'bfloat16','seed':20261211,'weights':'uniform',
                      'routing':{'pattern':'balanced','distinct_ranks':True}},
            'execution': {'nproc_per_node':8,'first_npu':0,'master_port':MASTER_PORT,
                          'warmup':1,'iterations':2,'alignment':'none','profile':False},
            'backend_options': {'verify_cross_rank':True}}


def main():
    global CAPTURE_DIR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；本小例固定使用 ma-0/ma-1，各 8 张卡')
    parser.add_argument('--hccl-mode',choices=('AIV','AI_CPU'),default=None,
                        help='本次进程的 HCCL 展开模式；默认不设置，使用 CANN 默认模式')
    args=parser.parse_args()
    mode=args.hccl_mode
    if args.args_file:
        fields=json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(fields,dict) and not set(fields)-{'hccl_mode'},'Unsupported smoke arguments'
        mode=fields.get('hccl_mode',mode)
    assert mode in (None,'AIV','AI_CPU'),'Unsupported HCCL mode'
    job_id = 'mc2-16p-' + ((mode.lower()+'-') if mode else '') + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
    job = PC_ROOT / 'run/experiments' / job_id
    job.mkdir(parents=True, exist_ok=False)
    CAPTURE_DIR = job / 'ssh-captures'
    CAPTURE_DIR.mkdir()
    result = {'job_id': job_id,'source_commit':SOURCE,'hosts':list(HOSTS),'world_size':16,
              'npu_launch_attempted':False,'status':'blocked','job_directory':str(job),'formal_benchmark':False}

    def save():
        (job/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        assert len(json.dumps(result).encode()) < 60000, 'Detailed results retained in the job directory'
        print(json.dumps(result))
        if result['status'] != 'passed':
            errors=[{'rank':r.get('rank'),'error':str(r.get('error',''))[:300]} for r in result.get('ranks',[]) if r.get('error')]
            print(json.dumps({'status':result['status'],'reason':result.get('reason',result.get('error')),
                              'job_directory':str(job),'rank_errors':errors[:3]}),file=sys.stderr)
            raise SystemExit(1)

    pc_sha = subprocess.run(['git','-C',str(PC_ROOT),'rev-parse','HEAD'],capture_output=True,text=True,timeout=10)
    if pc_sha.returncode or pc_sha.stdout.strip() != SOURCE:
        result['reason']='green_pc_checkout_revision_mismatch';save();return
    origin = subprocess.run(['git','-C',str(PC_ROOT),'remote','get-url','origin'],capture_output=True,text=True,timeout=10)
    dirty = subprocess.run(['git','-C',str(PC_ROOT),'status','--porcelain','--untracked-files=no'],capture_output=True,text=True,timeout=10)
    if origin.returncode or origin.stdout.strip() not in ('https://github.com/LingquLab/ArcVexa.git','git@github.com:LingquLab/ArcVexa.git') or dirty.returncode or dirty.stdout.strip():
        result['reason']='green_pc_checkout_origin_or_worktree_mismatch';save();return
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        before = list(pool.map(lambda h: remote(h,PREFLIGHT,activate=True), HOSTS))
    result['preflight'] = dict(zip(HOSTS,before))
    if not all(e.get('ready') for e in before):
        result['reason']='preflight_failed_or_devices_not_idle';save();return
    if len({e['boot_id'] for e in before}) != 2:
        result['reason']='expected_two_distinct_hosts';save();return
    result['network'] = network_check()
    if not result['network']['ready']:
        result['reason']='node_tcp_connectivity_failed';save();return
    wrapper = REMOTE_ROOT + '/run/scripts/' + job_id + '/locked_python'
    installer = 'import base64,json,pathlib\np=pathlib.Path(' + repr(wrapper) + ')\np.parent.mkdir(parents=True,exist_ok=False)\np.write_bytes(base64.b64decode(' + repr(base64.b64encode(LOCKED_WORKER.encode()).decode()) + '))\np.chmod(0o700)\nprint("ARCVEXA_REMOTE_RESULT "+json.dumps({"ready":True}))\n'
    installed = {h:remote(h,installer) for h in HOSTS}
    result['worker_guards'] = installed
    if not all(e.get('ready') for e in installed.values()):
        result['reason']='worker_guard_setup_failed';save();return
    # 使用 checkout 原有 controller、Worker、MC2 adapter；仅 Worker 入口增加资源锁和占用门控。
    sys.path.insert(0,str(PC_ROOT/'src'))
    from arcvexa.control import cases,controller
    case = cases.normalize(case_definition(wrapper,mode))
    (job/'case.json').write_text(json.dumps(case,indent=2),encoding='utf-8')
    result['input'] = case['input'];result['execution'] = case['execution']
    result['communication']={'backend':'hccl','interface':'ens0f0','connect_timeout_seconds':120,
                             'execute_timeout_seconds':45,'op_expansion_mode':mode or 'CANN default'}
    result['npu_launch_attempted']=True
    try:
        with (job/'controller.log').open('w',encoding='utf-8') as log, contextlib.redirect_stdout(log):
            rc = controller.execute([case],str(job/'controller'),False)
        result['controller_exit_code']=rc
        summaries = list((job/'controller').glob('*/summary.json'))
        records = json.loads(summaries[0].read_text(encoding='utf-8')) if len(summaries)==1 else []
        result['framework_status']=records[0].get('status') if records else 'missing_summary'
        ranks=[];nodes=[]
        for record in records:
            for node in record.get('nodes',[]):
                nodes.append({k:node.get(k) for k in ('host','rank','returncode','artifact_dir','operator_cleanup','platform_sha')})
                for rank in node.get('operator_results',[]):
                    item={k:rank.get(k) for k in ('rank','world_size','device','status','cleanup','coordination_backend','error','correctness','dispatch_correctness')}
                    if isinstance(item.get('error'),str):item['error']=item['error'][:1200]
                    checks=rank.get('dispatch_correctness') or {}
                    counts=checks.get('source_rank_counts',[])
                    first=(rank['rank']//8)*8
                    item['cross_node_rows']=sum(n for i,n in enumerate(counts) if not first<=i<first+8)
                    ranks.append(item)
        result['nodes']=nodes;result['ranks']=ranks
        passed=rc==0 and len(ranks)==16 and {r['rank'] for r in ranks}==set(range(16))
        passed=passed and all(r['status']=='passed' and r['cleanup']=='completed' and r['world_size']==16 and r['device']==r['rank']%8
                             and r['coordination_backend']=='hccl' and (r['dispatch_correctness'] or {}).get('passed') and r['cross_node_rows']>0 for r in ranks)
        result['status']='passed' if passed else 'failed'
        if not passed:
            result['node_log_tails']={p.name:p.read_text(encoding='utf-8',errors='replace')[-2500:]
                                     for p in (job/'controller').glob('*/*/node-*.log')}
    except Exception as e:
        result.update(status='failed',error=type(e).__name__+': '+str(e)[:800])
    finally:
        post=OCCUPANCY+'\nprint("ARCVEXA_REMOTE_RESULT "+json.dumps(occupancy()))\n'
        result['occupancy_after']={h:remote(h,post) for h in HOSTS}
        save()


if __name__=='__main__':
    main()
