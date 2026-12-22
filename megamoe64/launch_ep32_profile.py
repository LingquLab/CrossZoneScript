"""Reuse the prepared candidate; wait for idle10s, then run one 32P profile."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time

JOB = '7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923'
REV = '51211142d65f01b90167d3eb0ffc32d264b6f701'
SRC = '/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142/source-r5/DeepGEMM-Ascend'
BUILD = SRC + '/.build/pooled_full5'
CASE = '/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142/case-ep32-bs1024-l6-f1-opt23-profile1-i2'
RUN_ID = 'e76b5b4c-ep32-51211142-bs1024-l6-opt23-p1-i2'
NODES = [('10.129.108.192',30062),('10.129.107.164',30106),
         ('10.129.111.95',30107),('10.129.111.111',30108)]
SDKS = ['/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk',
        '/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187']

NODE = r'''
import concurrent.futures,hashlib,json,os,pathlib,shlex,signal,subprocess,sys,time
assert os.environ.get('MA_JOB_NAME')=='ma-job-'+C['job']
assert os.environ.get('VC_TASK_INDEX')==str(C['index'])
src=pathlib.Path(C['src']);build=pathlib.Path(C['build']);case=pathlib.Path(C['case']);idx=C['index']
assert (src/'.candidate_revision').read_text().strip()==C['revision']
sys.path.insert(0,str(src/'tests/megamoe_pooled'))
from combine_occupancy import probe_device

if C['mode']=='idle':
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(probe_device,range(8)))
    print(json.dumps({'worker':idx,'idle':all(x['state']=='idle' for x in rows),
          'devices':[{'device':x['device'],'state':x['state'],'process_count':len(x['pids'])} for x in rows]}))
    raise SystemExit(0)

sdk=next((pathlib.Path(p) for p in C['sdks'] if (pathlib.Path(p)/'lib64/libtile-comm.so').is_file()),None)
assert sdk is not None,'TileXR SDK missing'
env_proc=subprocess.run(['bash','-lc','source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null && env -0'],
                        capture_output=True,timeout=15)
assert env_proc.returncode==0,'CANN environment setup failed'
env=dict(os.environ)
for pair in env_proc.stdout.split(b'\0'):
    if b'=' in pair:
        key,value=pair.split(b'=',1)
        env[key.decode()]=value.decode()
env.update(TILEXR_PREFIX=str(sdk),TILEXR_TEST_RUN_ID=C['run_id'],
           COMBINE_WQE_BATCH='32',COMBINE_R3='1',COMBINE_M2='0',
           LD_LIBRARY_PATH=str(sdk/'lib64')+':'+env.get('LD_LIBRARY_PATH',''))
env.pop('COMBINE_SLICE_CHANNELS',None)
local=pathlib.Path('/tmp/tilexr/hapi-dhp')/('ma-job-'+C['job'])/C['run_id']
for name in ['pycache','jit_cache','runtime_logs']:(local/name).mkdir(parents=True,exist_ok=True)
env.update(PYTHONPYCACHEPREFIX=str(local/'pycache'),ASCEND_CACHE_PATH=str(local/'jit_cache'),ASCEND_PROCESS_LOG_PATH=str(local/'runtime_logs'))
if C['mode']=='setup':
    observed={name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in C['artifacts']}
    assert observed==C['artifacts'],'Build artifacts differ across workers'
    p=subprocess.run(['ldd',str(build/'full5_distributed_host')],env=env,capture_output=True,text=True,timeout=15)
    assert p.returncode==0 and 'not found' not in p.stdout,'Host runtime dependency missing'
    print(json.dumps({'worker':idx,'ready':True,'artifacts_match':True,'runtime_dependencies_ready':True}))
    raise SystemExit(0)

assert C['mode']=='run'
out=case/('node-'+str(idx));out.mkdir(parents=True,exist_ok=False)
cmd=['python3',str(src/'tests/megamoe_pooled/run_full5_distributed.py'),
     '--nnodes','4','--node-rank',str(idx),'--local-ranks','8',
     '--master-addr',C['master'],'--master-port','29700','--domain','22',
     '--tokens','1024','--local-experts','6','--topk','6','--shared','1',
     '--gmm-opt','23','--verify','1','--warmup','5','--iterations','25',
     '--clock-align','1','--cold-l2','1','--profile','1','--timeout','300',
     '--build-dir',str(build),'--log-dir',str(out/'logs'),'--profile-dir',str(case/'profile')]

def owned():
    found=[]
    for path in pathlib.Path('/proc').iterdir():
        if not path.name.isdigit():continue
        try:
            if ('TILEXR_TEST_RUN_ID='+C['run_id']).encode() not in (path/'environ').read_bytes().split(b'\0'):continue
            argv=(path/'cmdline').read_bytes().split(b'\0')
            if str(build/'full5_distributed_host').encode() not in argv and str(src/'tests/megamoe_pooled/run_full5_distributed.py').encode() not in argv:continue
            found.append((int(path.name),(path/'stat').read_text().rsplit(')',1)[1].split()[19]))
        except (OSError,IndexError):pass
    return found

def cleanup():
    for sig in (signal.SIGTERM,signal.SIGKILL):
        records=owned()
        for pid,start in records:
            try:
                if (pid,start) in owned() and os.getpgid(pid)==pid:os.killpg(pid,sig)
            except ProcessLookupError:pass
        if records:time.sleep(1)
    return owned()

code=1
try:
    with (out/'launcher.stdout').open('wb') as stdout,(out/'launcher.stderr').open('wb') as stderr:
        proc=subprocess.Popen(cmd,cwd=src,env=env,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,start_new_session=True)
        try:code=proc.wait(timeout=330)
        except subprocess.TimeoutExpired:code=124
finally:
    remaining=cleanup()
files=list((out/'logs').glob('*/result.json'))
result=json.loads(files[0].read_text()) if len(files)==1 else {}
ok=code==0 and result.get('status')=='PASS' and not remaining
row={'worker':idx,'pass':ok,'launcher_exit':code,'remaining_owned_processes':len(remaining),
     'ranks':result.get('ranks',[]),'summary':result.get('summary',{}),'log_dir':result.get('log_dir','')}
(out/'node-result.json').write_text(json.dumps(row,indent=2)+'\n')
print(json.dumps(row,separators=(',',':')))
raise SystemExit(0 if ok else 1)
'''


def remote_main():
    assert os.environ.get('MA_JOB_NAME')=='ma-job-'+JOB
    assert os.environ.get('VC_TASK_INDEX')=='0'
    case=Path(CASE)
    prior=case.parent/'case-ep32-bs1024-l6-f1-opt23-profile1-i1'/'execution.json'
    old=json.loads(prior.read_text())
    assert old['status']=='BLOCKED' and old['npu_started'] is False, 'Previous run requires inspection'
    case.mkdir(parents=True,exist_ok=False)
    receipt=case/'execution.json'
    report={'job_id':JOB,'revision':REV,'run_id':RUN_ID,'case':CASE,'world':32,
            'tokens':1024,'local_experts':6,'shared':1,'gmm_opt':23,'profile':1,
            'status':'PREPARING','npu_started':False}
    def save():receipt.write_text(json.dumps(report,indent=2)+'\n')
    save()
    assert (Path(SRC)/'.candidate_revision').read_text().strip()==REV
    manifest=json.loads((Path(SRC)/'.candidate_manifest.json').read_text())
    assert hashlib.sha256(json.dumps(manifest,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()=='0806f24aecc8a190ce611d5728661c3fe6f90212e55217381b61f23e9871c93a'
    assert all(hashlib.sha256((Path(SRC)/name).read_bytes()).hexdigest()==digest for name,mode,digest in manifest)
    artifacts={name:hashlib.sha256((Path(BUILD)/name).read_bytes()).hexdigest()
               for name in ['full5_distributed.o','full5_distributed_profiled.o','full5_distributed_host']}
    report['artifacts']=artifacts
    def invoke(index,mode):
        config={'job':JOB,'revision':REV,'index':index,'src':SRC,'build':BUILD,'case':CASE,
                'run_id':RUN_ID,'master':NODES[0][0],'sdks':SDKS,'artifacts':artifacts,'mode':mode}
        code='C='+repr(config)+'\n'+NODE
        ip,port=NODES[index]
        argv=['python3','-'] if index==0 else ['ssh','-T','-F','/dev/null','-o','BatchMode=yes',
              '-o','ConnectTimeout=8','-o','ConnectionAttempts=1','-o','StrictHostKeyChecking=accept-new',
              '-p',str(port),'root@'+ip,'python3 -']
        try:
            p=subprocess.run(argv,input=code,capture_output=True,text=True,timeout=380 if mode=='run' else 40)
            if mode!='idle':
                (case/(mode+'-node'+str(index)+'.stdout')).write_text(p.stdout)
                (case/(mode+'-node'+str(index)+'.stderr')).write_text(p.stderr)
            rows=[json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
            if p.returncode==0 and rows:return rows[-1]
            return {'worker':index,'ok':False,'error':'Worker '+mode+' failed','exit_code':p.returncode}
        except subprocess.TimeoutExpired:
            return {'worker':index,'ok':False,'error':'Worker '+mode+' deadline reached'}
    def all_nodes(mode):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(lambda i:invoke(i,mode),range(4)))
    try:
        setup=all_nodes('setup');report['setup']=setup;save()
        assert all(row.get('ready') for row in setup),'Runtime or artifact checks failed'
        stable=None;deadline=time.monotonic()+120;polls=[]
        report['status']='WAIT_IDLE_10S';save()
        while True:
            sample=all_nodes('idle');now=time.monotonic()
            polls.append({'monotonic':now,'nodes':sample})
            if all(row.get('idle') for row in sample):
                if stable is None:stable=now
                if now-stable>=10:break
            else:stable=None
            if now>=deadline:raise RuntimeError('All32 idle10s condition not reached within120s; no NPU test launched')
            time.sleep(2)
        (case/'preflight-occupancy.json').write_text(json.dumps(polls,indent=2)+'\n')
        report['idle_stable_seconds']=round(now-stable,3)
        # Check only this run's bootstrap port, without terminating any owner.
        import socket
        with socket.socket() as sock:sock.bind((NODES[0][0],29722))
        report.update(status='RUNNING',npu_started=True);save()
        nodes=all_nodes('run');report['nodes']=nodes
        assert all(row.get('pass') for row in nodes),'One or more node launchers failed'
        assert sorted(rank for row in nodes for rank in row['ranks'])==list(range(32))
        summary=nodes[0].get('summary',{})
        verifies=summary.get('FULL5_VERIFY',[])
        assert len(verifies)==2 and all('status=PASS' in line for line in verifies),'Missing two global verification epochs'
        benchmark=summary.get('FULL5_BENCH_SUMMARY',[])
        assert benchmark,'Missing benchmark summary'
        prof=case/'profile/profile_cluster_summary.json'
        data=json.loads(prof.read_text())
        assert data.get('world_size')==32 and len(data.get('ranks',[]))==32,'Profile does not contain32 ranks'
        traces=list((case/'profile').glob('chrome_trace_*.json'))
        assert traces,'No Perfetto trace generated'
        report.update(status='PASS',verification=verifies,benchmark=benchmark,
                      profile_summary=str(prof),trace_files=[str(p) for p in traces])
    except Exception as exc:
        if 'polls' in locals():(case/'preflight-occupancy.json').write_text(json.dumps(polls,indent=2)+'\n')
        report.update(status='FAIL' if report['npu_started'] else 'BLOCKED',error=str(exc)[:240])
    save()
    brief={k:v for k,v in report.items() if k not in ['nodes','artifacts']}
    brief['nodes']=[{k:v for k,v in row.items() if k!='summary'} for row in report.get('nodes',[])]
    payload=json.dumps(brief,separators=(',',':'))
    if report['status']!='PASS':
        print(payload[:2500],file=sys.stderr)
        raise SystemExit(1)
    print(payload)


def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    profile=Path(os.environ.get('USERPROFILE','C:/Users/d00943142'))
    key=next((p for p in [profile/'.ssh/public_huabei3_fp8.pem',profile/'.ssh/public_huabei3_fp8'] if p.is_file()),None)
    assert ssh.is_file() and key is not None
    source=Path(__file__).read_text(encoding='utf-8')
    with tempfile.TemporaryDirectory() as tmp:
        config=Path(tmp)/'ssh-config';config.write_text('')
        argv=[str(ssh),'-T','-F',str(config),'-o','BatchMode=yes','-o','IdentitiesOnly=yes',
              '-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-o','ServerAliveInterval=10',
              '-o','ServerAliveCountMax=3','-o','ProxyCommand=none','-o','ProxyJump=none',
              '-o','StrictHostKeyChecking=accept-new','-i',str(key),'-p','31811',
              'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',
              'env','EP32_LAUNCH_REMOTE=1','python3','-']
        p=subprocess.run(argv,input=source,capture_output=True,text=True,timeout=750)
    Path('launch.stdout').write_text(p.stdout,encoding='utf-8')
    Path('launch.stderr').write_text(p.stderr,encoding='utf-8')
    if p.returncode:
        print(p.stderr[-2600:],file=sys.stderr)
    else:
        rows=[json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
        assert len(rows)==1 and rows[0]['status']=='PASS'
        print(json.dumps(rows[0],separators=(',',':')))
    raise SystemExit(p.returncode)


if __name__=='__main__':
    if os.environ.get('EP32_LAUNCH_REMOTE')=='1':remote_main()
    else:main()
