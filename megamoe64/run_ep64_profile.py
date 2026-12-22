"""Build and run one pinned 64P FULL5 profile on the operator-provided clock job."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import time

JOB = '7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923'
GATEWAY = 'csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
GATEWAY_PORT = 31811
REV = '51211142d65f01b90167d3eb0ffc32d264b6f701'
WORKERS = [('10.129.108.192', 30062), ('10.129.107.164', 30106),
           ('10.129.111.95', 30107), ('10.129.111.111', 30108),
           ('10.129.111.151', 30109), ('10.129.110.35', 30110),
           ('10.129.104.41', 30111), ('10.129.107.34', 30112)]
MASTER = WORKERS[0][0]
RUN = '/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142'
SRC = RUN + '/DeepGEMM-Ascend'
BUILD = SRC + '/.build/pooled_full5'
SDK_CANDIDATES = [
    '/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk',
    '/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187',
]

NODE_SETUP = r'''
import json,os,pathlib,re,subprocess,socket
assert os.environ.get('MA_JOB_NAME') == 'ma-job-' + JOB
assert os.environ.get('VC_TASK_INDEX') == str(INDEX)
p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20)
assert p.returncode == 0
text=p.stdout
health=re.findall(r'^\|\s*\d+\s*\|\s*Ascend\S*\s*\|\s*(\S+)',text,re.M)
print('__NODE__'+json.dumps({'worker':INDEX,'hostname':socket.gethostname(),'npu_count':len(list(pathlib.Path('/dev').glob('davinci[0-9]*'))),'healthy_count':health.count('OK'),'npu_query_exit':p.returncode}))
'''

def remote_python(worker, code, timeout):
    ip, port = WORKERS[worker]
    body = 'JOB=' + repr(JOB) + '\nINDEX=' + str(worker) + '\n' + code
    if worker == 0:
        argv = ['python3', '-']
    else:
        argv = ['ssh','-T','-F','/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=10',
                '-o','ConnectionAttempts=1','-o','StrictHostKeyChecking=accept-new','-p',str(port),
                'root@'+ip,'python3 -']
    return subprocess.run(argv,input=body,capture_output=True,text=True,timeout=timeout)

def main_remote():
    assert os.environ.get('MA_JOB_NAME') == 'ma-job-' + JOB
    root = Path(RUN)
    root.mkdir(parents=True, exist_ok=True)
    # Fetch and verify the exact candidate once on worker 0, on shared storage.
    fetch = r'''
import os, pathlib, shutil, subprocess
root=pathlib.Path(RUN); src=pathlib.Path(SRC)
root.mkdir(parents=True,exist_ok=True)
marker=src/'.candidate_revision'
if marker.is_file():
    got=marker.read_text().strip()
    assert got==REV, 'Existing staged source is a different revision: '+got
elif src.exists() and (src/'.git').exists():
    got=subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()
    assert got==REV, 'Existing source is a different revision: '+got
else:
    src.parent.mkdir(parents=True,exist_ok=True)
    subprocess.run(['git','clone','--quiet','https://github.com/LingquLab/DeepGEMM-Ascend.git',str(src)],check=True,timeout=300)
    subprocess.run(['git','-C',str(src),'fetch','--quiet','origin',REV],check=True,timeout=180)
    subprocess.run(['git','-C',str(src),'checkout','--quiet','--detach',REV],check=True,timeout=60)
    got=marker.read_text().strip() if marker.is_file() else subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()
assert got==REV
print(json.dumps({'source':str(src),'revision':got}))
'''
    # Inject constants into the fetch snippet.
    fetch = 'RUN='+repr(RUN)+'\nSRC='+repr(SRC)+'\nREV='+repr(REV)+'\n' + fetch
    p = remote_python(0, fetch, 520)
    assert p.returncode == 0, p.stderr[-800:]
    # Locate the already installed TileXR SDK and build the profiled objects.
    build_code = r'''
import json,os,pathlib,subprocess
src=pathlib.Path(SRC); build=pathlib.Path(BUILD)
sdk=next((pathlib.Path(x) for x in SDKS if (pathlib.Path(x)/'lib64/libtile-comm.so').is_file()),None)
assert sdk is not None, 'TileXR SDK not found'
env=dict(os.environ)
env['TILEXR_PREFIX']=str(sdk)
env['COMBINE_WQE_BATCH']='32';env['COMBINE_R3']='1';env['COMBINE_M2']='0'
cann='/usr/local/Ascend/cann-9.2.2/set_env.sh'
if pathlib.Path(cann).is_file():
    shell='source '+cann+' && export TILEXR_PREFIX='+str(sdk)+' COMBINE_WQE_BATCH=32 COMBINE_R3=1 COMBINE_M2=0 && bash tests/megamoe_pooled/run_full5_distributed.sh build '+str(build)
else:
    shell='export TILEXR_PREFIX='+str(sdk)+' COMBINE_WQE_BATCH=32 COMBINE_R3=1 COMBINE_M2=0 && bash tests/megamoe_pooled/run_full5_distributed.sh build '+str(build)
p=subprocess.run(['bash','-lc',shell],cwd=src,env=env,text=True,capture_output=True,timeout=900)
print(p.stdout[-4000:]);print(p.stderr[-1000:],file=__import__('sys').stderr)
assert p.returncode==0
assert (build/'full5_distributed_profiled.o').is_file() and (build/'full5_distributed_host').is_file()
print(json.dumps({'build':str(build),'tilexr_prefix':str(sdk),'build_exit':p.returncode}))
'''
    build_code = 'SRC='+repr(SRC)+'\nBUILD='+repr(BUILD)+'\nSDKS='+repr(SDK_CANDIDATES)+'\n' + build_code
    p = remote_python(0, build_code, 1000)
    assert p.returncode == 0, p.stderr[-1500:]
    # Each worker launches its own 8 local ranks; all write to the shared run tree.
    run_code = r'''
import json,os,pathlib,subprocess
src=pathlib.Path(SRC); build=pathlib.Path(BUILD); out=pathlib.Path(RUN)/('node-'+str(INDEX));out.mkdir(parents=True,exist_ok=True)
sdk=next((pathlib.Path(x) for x in SDKS if (pathlib.Path(x)/'lib64/libtile-comm.so').is_file()),None);assert sdk
cann='/usr/local/Ascend/cann-9.2.2/set_env.sh'
cmd=['python3',str(src/'tests/megamoe_pooled/run_full5_distributed.py'),'--nnodes','8','--node-rank',str(INDEX),'--local-ranks','8','--master-addr',MASTER,'--master-port','29700','--domain','21','--tokens','1024','--local-experts','6','--topk','6','--shared','1','--verify','1','--warmup','5','--iterations','25','--clock-align','1','--cold-l2','1','--profile','1','--timeout','300','--build-dir',str(build),'--log-dir',str(out/'logs'),'--profile-dir',str(out/'profile')]
env=dict(os.environ,TILEXR_PREFIX=str(sdk),COMBINE_WQE_BATCH='32',COMBINE_R3='1',COMBINE_M2='0')
shell=''
if pathlib.Path(cann).is_file(): shell='source '+cann+' && '
shell += ' '.join(__import__('shlex').quote(x) for x in cmd)
p=subprocess.run(['bash','-lc',shell],cwd=src,env=env,text=True,capture_output=True,timeout=420)
(out/'stdout.log').write_text(p.stdout);(out/'stderr.log').write_text(p.stderr)
print(json.dumps({'worker':INDEX,'exit_code':p.returncode,'result_files':[str(x) for x in out.rglob('result.json')], 'profile_files':[str(x) for x in out.rglob('profile_cluster_summary.json')]}))
assert p.returncode==0
'''
    run_code = 'SRC='+repr(SRC)+'\nBUILD='+repr(BUILD)+'\nRUN='+repr(RUN)+'\nSDKS='+repr(SDK_CANDIDATES)+'\nMASTER='+repr(MASTER)+'\n' + run_code
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures=[pool.submit(remote_python,i,run_code,500) for i in range(8)]
        for i,f in enumerate(futures):
            q=f.result()
            rows=[json.loads(x) for x in q.stdout.splitlines() if x.startswith('{')]
            results.append(rows[-1] if rows else {'worker':i,'exit_code':q.returncode,'error':q.stderr[-500:]})
    report={'status':'PASS' if all(x.get('exit_code')==0 for x in results) else 'FAIL','job_id':JOB,'revision':REV,'world':64,'results':results,'run_root':RUN,'profile_pattern':RUN+'/node-*/profile/profile_cluster_summary.json','tests_started':True}
    Path('ep64-profile-result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,separators=(',',':')))
    assert report['status']=='PASS'

def main():
    # Git EXEC starts in the green Windows session, outside ModelArts. Re-enter
    # the operator-provided job gateway before touching any job state.
    ssh = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    profile = Path(os.environ.get('USERPROFILE', 'C:/Users/d00943142'))
    key = next((p for p in (profile / '.ssh/public_huabei3_fp8.pem',
                            profile / '.ssh/public_huabei3_fp8') if p.is_file()), None)
    assert ssh.is_file() and key is not None, 'OpenSSH or operator key unavailable'
    source = Path(__file__).read_text(encoding='utf-8')
    # The job cannot reach GitHub directly. Fetch the pinned source from GitHub
    # on this green host and stream a local archive into the job gateway.
    import tempfile, tarfile
    with tempfile.TemporaryDirectory(prefix='ep64-source-') as tmp:
        checkout = Path(tmp) / 'checkout'
        subprocess.run(['git','clone','--quiet','https://github.com/LingquLab/DeepGEMM-Ascend.git',str(checkout)],check=True,timeout=300)
        subprocess.run(['git','-C',str(checkout),'fetch','--quiet','origin',REV],check=True,timeout=180)
        subprocess.run(['git','-C',str(checkout),'checkout','--quiet','--detach',REV],check=True,timeout=60)
        assert subprocess.check_output(['git','-C',str(checkout),'rev-parse','HEAD'],text=True).strip()==REV
        stage = Path(tmp) / 'DeepGEMM-Ascend'
        stage.mkdir()
        archive = subprocess.check_output(['git','-C',str(checkout),'archive','--format=tar',REV])
        tarfile.TarFile(fileobj=__import__('io').BytesIO(archive),mode='r:').extractall(stage)
        (stage/'.candidate_revision').write_text(REV+'\n',encoding='utf-8')
        tarpath = Path(tmp) / 'source.tar.gz'
        with tarfile.open(tarpath,'w:gz') as tf:
            tf.add(stage,arcname='DeepGEMM-Ascend',recursive=True)
        # Stage into the shared job path using the gateway's shell tar reader.
        stage_argv = [str(ssh), '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                      '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1',
                      '-o', 'StrictHostKeyChecking=accept-new', '-i', str(key),
                      '-p', str(GATEWAY_PORT), 'root@' + GATEWAY,
                      "mkdir -p /mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142 && tar -xzf - -C /mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142"]
        with tarpath.open('rb') as src_tar:
            staged = subprocess.run(stage_argv,input=src_tar.read(),capture_output=True,timeout=180)
        assert staged.returncode==0, staged.stderr.decode(errors='replace')[-500:]
    argv = [str(ssh), '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
            '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1',
            '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3',
            '-o', 'StrictHostKeyChecking=accept-new', '-i', str(key),
            '-p', str(GATEWAY_PORT), 'root@' + GATEWAY, 'env',
            'EP64_REMOTE=1', 'python3', '-']
    p = subprocess.run(argv, input=source, capture_output=True, text=True, timeout=1900)
    print(p.stdout, end='')
    if p.returncode != 0 and p.stderr:
        print(p.stderr[-2000:], file=__import__('sys').stderr)
    raise SystemExit(p.returncode)

if __name__=='__main__':
    if os.environ.get('EP64_REMOTE') == '1':
        main_remote()
    else:
        main()
