"""独立部署 c93fc3b wheel，复用六组EP32参数并在Windows保存测试证据。

Deploy one immutable wheel on 83/86, verify imports and idle devices, then run
the retained dispatch benchmark without replacing shared packages or resetting NPUs.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import subprocess
import tarfile
import time
import uuid

REV = '7f2e7d83fd765fba1b601b1ab07c7d1f3cf7895f'
BUILD = '/root/deepep-build-validation/v2-7f2f7c6-243a78ec'
HOSTS = ['90.90.93.83', '90.90.93.86']
WHEEL_SHA = 'a70163968dbac19002d34d1879758ae53b918bc99ae41971f79d60c898ffddc2'

SETUP = r'''
import pathlib,subprocess,json,os,hashlib
root=pathlib.Path(ROOT)
wheels=list((root/'wheels').glob('*.whl'));assert len(wheels)==1
assert hashlib.sha256(wheels[0].read_bytes()).hexdigest()==WHEEL_SHA
base='/home/z00825995/envs/py311_zzh/bin/python';py=str(root/'env/bin/python')
logs=root/'logs';logs.mkdir()
steps=[('venv',[base,'-m','venv','--system-site-packages','--without-pip',str(root/'env')]),
       ('install',[py,'-m','pip','install','--no-index','--no-deps','--ignore-installed',str(wheels[0])])]
for label,args in steps:
 r=subprocess.run(args,capture_output=True,text=True,timeout=90)
 (logs/(label+'.log')).write_text(r.stdout+r.stderr)
 assert r.returncode==0,label+' failed'
code="""import torch,torch_npu,pathlib,json,inspect,hashlib
import deep_ep
from deep_ep._native import require_native
from deep_ep._store import StoreGroup
n=require_native('dispatch test')
root=pathlib.Path(ROOT)
assert pathlib.Path(deep_ep.__file__).is_relative_to(root/'env')
assert pathlib.Path(n.__file__).is_relative_to(root/'env')
assert 'standalone' in inspect.signature(StoreGroup.from_env).parameters
rdma=getattr(n,'low_latency_rdma_enabled');rdma=rdma() if callable(rdma) else rdma
assert rdma
libraries=[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in pathlib.Path(deep_ep.__file__).parent.rglob('*.so')]
print(json.dumps({'packaged_device_libraries':libraries,'package':deep_ep.__file__,'native':n.__file__,'native_sha256':hashlib.sha256(pathlib.Path(n.__file__).read_bytes()).hexdigest(),'implementation':getattr(n,'low_latency_implementation',None),'rdma':bool(rdma),'visible_devices':torch.npu.device_count()}))
""".replace('ROOT',repr(str(root)))
r=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && exec "$1" -c "$2"','bash',py,code],cwd=root,capture_output=True,text=True,timeout=60)
(logs/'import.log').write_text(r.stdout+r.stderr)
assert r.returncode==0,'Installed wheel import failed'
print(json.dumps({'ready':True,'import':json.loads(r.stdout)}))
'''

PROBE = r'''
import subprocess,json,re,os,concurrent.futures,socket
def probe(i):
 try:
  r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=8,env=dict(os.environ,LC_ALL='C'))
  idle=r.returncode==0 and not re.search(r'Process id\s*:',r.stdout) and bool(re.search(r'NPU ID\s*:\s*'+str(i)+r'(\s|$)',r.stdout))
  return idle
 except Exception:return False
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as p:free=list(p.map(probe,range(16)))
ports=True
for port in [30528,30529]:
 s=socket.socket()
 try:s.bind(('0.0.0.0',port))
 except OSError:ports=False
 finally:s.close()
print(json.dumps({'ready':all(free) and ports,'unavailable_devices':[i for i,x in enumerate(free) if not x],'ports_available':ports}))
'''

RUN = r'''
import pathlib,subprocess,json,os,signal
root=pathlib.Path(ROOT);node=NODE
original=root/'tests/elastic/test_ep_low_latency.py'
text=original.read_text()
needle='    recv, recv_idx, recv_weights, handle, event = trace_call(args, "dispatch.invoke", dispatch)'
assert text.count(needle)==1
identity="\n    assert getattr(handle, 'dispatch_implementation', None) == 'ubx'\n    (Path(args.run_directory) / ('ubx_identity_rank_%03d.json' % rank)).write_text(json.dumps({'rank':rank,'implementation':handle.dispatch_implementation,'correctness_repeats':args.correctness_repeats,'max_tokens_per_rank':m}))"
probe=original.with_name('v2_correctness_probe.py');probe.write_text(text.replace(needle,needle+identity))
args=[str(root/'env/bin/python'),str(root/'tests/elastic/v2_correctness_probe.py'),'--num-processes','16','--num-nodes','2','--node-rank',str(node),'--master-addr','90.90.93.83','--master-port','30528','--shmem-ip-port','tcp://90.90.93.83:30529','--backend','rdma','--group-backend','tcpstore','--num-tokens','32','--num-max-tokens-per-rank','128','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync',str(CPU_SYNC),'--seed','20261128','--dispatch-only','--skip-perf-test','--correctness-repeats','4','--trace-ops','--warmup','10','--num-iters','100','--perf-tail','50','--output-dir',str(root/'profiles'),'--run-name','baseline','--output',str(root/'result.json')]
env=dict(os.environ)
for name in list(env):
 if name.startswith('DEEPEP_UBX_'):env.pop(name)
for name in ['PYTHONPATH','SHMEM_ROOT','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','RANK_TABLE_FILE','HCCL_RANK_TABLE_FILE']:env.pop(name,None)
env.update({'OMP_NUM_THREADS':'1','HCCL_RDMA_TC':'236','HCCL_RDMA_SL':'5','HCCL_SOCKET_FAMILY':'AF_INET','HCCL_SOCKET_IFNAME':'virbr0','ASCEND_PROF_SK_ON':'0','ASCEND_LAUNCH_BLOCKING':'0','PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1','DEEPEP_UBX_TRANSPORT':'tilexr','TILEXR_RDMA_DEVICE':'hrn5_0','TILEXR_RDMA_MODE':'aiv','TILEXR_RDMA_DMA_MODE':'indep_ub','TILEXR_RDMA_DB_MODE':'hard','TILEXR_RDMA_GID_INDEX':str(2 if node==0 else 1),'TILEXR_RDMA_MTU':'4096','TILEXR_RDMA_TIMEOUT_MS':'30000','DEEPEP_LL_DISPATCH_IMPL':'ubx','EP_JIT_CACHE_DIR':str(root/'jit-cache'),'DEEPEP_UBX_REMOTE_SEND_CORES':'16','DEEPEP_UBX_LOCAL_SEND_CORES':'8','DEEPEP_UBX_RELAY_CORES':'16','DEEPEP_UBX_RECV_CORES':'16','DEEPEP_UBX_MAX_TOKENS':'2','DEEPEP_LL_BACKEND':'rdma','DEEPEP_LL_RUN_REVISION':REV,'ASCEND_PROCESS_LOG_PATH':str(root/'logs/ascend')})
(root/'manifest.json').write_text(json.dumps({'revision':REV,'wheel_sha256':WHEEL_SHA,'arguments':args,'node':node,'environment':{k:env[k] for k in ['DEEPEP_UBX_TRANSPORT','TILEXR_RDMA_DEVICE','TILEXR_RDMA_MODE','TILEXR_RDMA_DMA_MODE','TILEXR_RDMA_DB_MODE','TILEXR_RDMA_GID_INDEX','TILEXR_RDMA_MTU','TILEXR_RDMA_TIMEOUT_MS','DEEPEP_LL_DISPATCH_IMPL','EP_JIT_CACHE_DIR','DEEPEP_UBX_REMOTE_SEND_CORES','DEEPEP_UBX_LOCAL_SEND_CORES','DEEPEP_UBX_RELAY_CORES','DEEPEP_UBX_RECV_CORES','DEEPEP_UBX_MAX_TOKENS','HCCL_RDMA_TC','HCCL_RDMA_SL','HCCL_SOCKET_IFNAME','HCCL_SOCKET_FAMILY']}},indent=2))
timed=False
with (root/'logs/test.log').open('wb') as f:
 p=subprocess.Popen(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && ulimit -Sn 65536 && unset RANK_TABLE_FILE HCCL_RANK_TABLE_FILE && exec "$@"','bash']+args,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
 try:rc=p.wait(timeout=480)
 except subprocess.TimeoutExpired:
  timed=True;os.killpg(p.pid,signal.SIGTERM)
  try:rc=p.wait(timeout=15)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);rc=p.wait(timeout=10)
  try:os.killpg(p.pid,signal.SIGKILL)
  except ProcessLookupError:pass
out={'node':node,'root':str(root),'exit_code':rc,'timed_out':timed,'result_exists':(root/'result.json').is_file()}
if rc:out['error_tail']=[s[:350] for s in (root/'logs/test.log').read_text(errors='replace').splitlines()[-8:]]
(root/'completion.json').write_text(json.dumps(out,indent=2));print(json.dumps(out))
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    settings = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    global WHEEL_SHA, BUILD
    BUILD = settings['build_root']
    assert BUILD.startswith('/root/deepep-build-validation/native-7f2e7d8-')
    WHEEL_SHA = settings['wheel_sha256']
    cpu_sync = int(settings['cpu_sync']); assert cpu_sync in (0, 1)
    output = Path(settings['output_dir']);output.mkdir(parents=True, exist_ok=False)
    run_id = 'native-7f2e7d8-cpusync%d-' % cpu_sync + uuid.uuid4().hex[:10]
    root = '/root/deepep-test-validation/' + run_id
    key = Path.home() / '.ssh/id_ed25519_deploy';assert key.is_file()
    prefix = ['ssh','-i',str(key),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3']
    state = dict(status='PREPARING', run_id=run_id, remote_root=root, hosts=HOSTS, revision=REV, local_dir=str(output))
    def save():
        (output/'state.json').write_text(json.dumps(state,indent=2),encoding='utf-8')
        (Path.cwd()/'personal-ep32-test-latest.json').write_text(json.dumps({'output_dir':str(output),'state_file':str(output/'state.json')}),encoding='utf-8')
    def remote(node, code, seconds=60):
        r=subprocess.run(prefix+['root@'+HOSTS[node],'python3 -'],input=code,capture_output=True,text=True,timeout=seconds)
        (output/('remote-node%d-last.stderr'%node)).write_text(r.stderr,encoding='utf-8')
        assert r.returncode==0,'Remote command failed on '+HOSTS[node]
        return json.loads(r.stdout)
    def both(code,seconds=60):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as p:
            return list(p.map(lambda n:remote(n,code(n) if callable(code) else code,seconds),range(2)))
    save()
    try:
        archive=output/'deployment.tar.gz'
        command='tar -czf - -C '+shlex.quote(BUILD) +' wheels -C '+shlex.quote(BUILD+'/source')+' tests'
        with archive.open('xb') as f:r=subprocess.run(prefix+['root@'+HOSTS[1],command],stdout=f,stderr=subprocess.PIPE,timeout=90)
        assert r.returncode==0
        with tarfile.open(archive) as t:assert all(not m.issym() and not m.islnk() and not PurePosixPath(m.name).is_absolute() and '..' not in PurePosixPath(m.name).parts for m in t.getmembers())
        for node in range(2):
            remote(node,'import pathlib,json;p=pathlib.Path('+repr(root)+');p.mkdir(parents=True);print(json.dumps({"created":True}))')
            with archive.open('rb') as f:r=subprocess.run(prefix+['root@'+HOSTS[node],'tar -xzf - -C '+shlex.quote(root)],stdin=f,capture_output=True,timeout=90)
            assert r.returncode==0
        def setup(n):return 'ROOT='+repr(root)+'\nWHEEL_SHA='+repr(WHEEL_SHA)+'\n'+SETUP
        state['setup']=both(setup,250);save()
        deadline=time.monotonic()+60
        state['status']='WAITING_FOR_RESOURCES';save()
        while True:
            status=both(PROBE,30);state['resource_status']=status;save()
            if all(s['ready'] for s in status):break
            assert time.monotonic()<deadline,'Resource wait expired; test not launched'
            time.sleep(10)
        state['status']='RUNNING';save()
        results=both(lambda n:'ROOT='+repr(root)+'\nNODE='+str(n)+'\nREV='+repr(REV)+'\nWHEEL_SHA='+repr(WHEEL_SHA)+'\n'+'\nCPU_SYNC='+str(cpu_sync)+'\n'+RUN,560)
        state['launch_results']=results;save()
        for node in range(2):
            archive_path=output/('node%d-results.tar.gz'%node)
            code=r'''import pathlib,tarfile,json,hashlib
root=pathlib.Path(ROOT);out=root/'results-export.tar.gz'
with tarfile.open(out,'w:gz') as t:
 for p in root.rglob('*'):
  if not p.is_file() or p.is_symlink():continue
  rel=p.relative_to(root)
  if rel.parts[0] in ['env','wheels','tests'] or p==out:continue
  if rel.parts[0]=='profiles' and p.suffix not in ['.json','.csv']:continue
  if rel.parts[0]=='logs' and p.name!='test.log':continue
  t.add(p,arcname=str(rel),recursive=False)
print(json.dumps({'archive':str(out),'sha256':hashlib.sha256(out.read_bytes()).hexdigest()}))
'''
            info=remote(node,'ROOT='+repr(root)+'\n'+code,90)
            with archive_path.open('xb') as f:r=subprocess.run(prefix+['root@'+HOSTS[node],'cat -- '+shlex.quote(info['archive'])],stdout=f,stderr=subprocess.PIPE,timeout=180)
            assert r.returncode==0 and hashlib.sha256(archive_path.read_bytes()).hexdigest()==info['sha256']
            target=output/('node%d'%node);target.mkdir()
            with tarfile.open(archive_path) as t:
                for member in t.getmembers():
                    path=PurePosixPath(member.name)
                    assert not path.is_absolute() and '..' not in path.parts and not member.issym() and not member.islnk()
                    if member.isdir():continue
                    assert member.isfile()
                    dest=target.joinpath(*path.parts);dest.parent.mkdir(parents=True,exist_ok=True)
                    with t.extractfile(member) as src,dest.open('xb') as sink:
                        import shutil
                        shutil.copyfileobj(src,sink)
        assert all(r['exit_code']==0 and not r['timed_out'] for r in results),'Benchmark failed; saved logs retained locally'
        report=json.loads((output/'node0/result.json').read_text())
        assert report['status']=='completed' and report['world_size']==32 and report['result_count']==1
        case=report['results'][0];c=case['config']
        assert case['correctness']=='passed' and case['tested_operations']==['dispatch']
        assert c['B']==32 and c['M']==128 and c['H']==3584 and c['num_experts']==384 and c['num_topk']==8 and c['dtype']=='fp8'
        assert report['config']['skip_perf_test'] and not report['config']['skip_check'] and report['config']['correctness_repeats']==4
        assert not report['config']['clock_align'] and report['config']['do_cpu_sync']==cpu_sync
        identities=[]
        kernels=[]
        for node in range(2):
            identities.extend(json.loads(p.read_text()) for p in (output/('node%d'%node)).rglob('ubx_identity_rank_*.json'))
            for p in (output/('node%d'%node)/'jit-cache').rglob('*'):
                if p.is_file() and p.stat().st_size<2000000 and p.suffix in ('.cpp','.cc','.cce','.asc','.cu'):
                    if 'dispatch_ubx_jit' in p.read_text(errors='replace'):
                        assert '#define DEEPEP_UBX_TILEXR_RDMA 1' in p.read_text(errors='replace')
                        assert 'tilexr_views' in p.read_text(errors='replace')
                        kernels.append({'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'entry':'dispatch_ubx_jit','transport':'tilexr','native_macro':True})
        assert len(identities)==32 and all(x['implementation']=='ubx' for x in identities)
        state.update(status='PASS',cpu_sync=cpu_sync,identities=identities,jit_kernel_sources=kernels,performance_tested=False);save()
        print(json.dumps({'status':'PASS','revision':REV,'wheel_sha256':WHEEL_SHA,'setup':state['setup'],'cpu_sync':cpu_sync,'output_dir':str(output),'remote_root':root,'ubx_identity_rank_count':len(identities),'jit_kernel_sources':kernels,'performance_tested':False}))
    except Exception as e:
        state.update(status='FAIL',error_type=type(e).__name__,error=str(e));save()
        print(json.dumps({'status':'FAIL','output_dir':str(output),'remote_root':root,'error_type':type(e).__name__,'error':str(e),'launch_results':state.get('launch_results',[])}))
        raise


if __name__=='__main__':main()
