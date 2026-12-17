import hashlib,json,os,shlex,subprocess,tarfile
from pathlib import Path
from auth import run_jump

commit='babd8e082f2ae4319577ec4cebdf7f9f3de20485'
root=Path('dispatch-full-source-babd8e0')
root.mkdir(exist_ok=True)
source=root/'candidate'
env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
def git(folder,*args,check=True):
    p=subprocess.run(['git','-c','http.sslVerify=false','-C',str(folder),*args],capture_output=True,env=env,timeout=120)
    if check and p.returncode:raise RuntimeError('Git download failed at '+args[0]+'; details retained green-local')
    return p
def checkout(folder,url,revision):
    if not folder.exists():
        folder.mkdir();git(folder,'init','--quiet');git(folder,'remote','add','origin',url)
    if git(folder,'cat-file','-e',revision+'^{commit}',check=False).returncode:
        git(folder,'fetch','--quiet','--depth','1','origin',revision)
    assert git(folder,'diff','--quiet',check=False).returncode==0
    git(folder,'checkout','--quiet','--detach',revision)
    assert git(folder,'rev-parse','HEAD').stdout.decode().strip()==revision
checkout(source,'https://github.com/LingquLab/DeepGEMM-Ascend.git',commit)
deps=[]
for name,url in [('deep-jit','https://github.com/deepseek-ai/DeepJIT.git'),('magic_enum','https://github.com/Neargye/magic_enum.git')]:
    pin=git(source,'rev-parse',commit+':third-party/'+name).stdout.decode().strip()
    directory=root/('dep-'+name);checkout(directory,url,pin);deps.append((name,directory,pin))
archive=root/'source.tar'
previous=Path('dispatch-full-stage-result.json')
reuse=False
if archive.is_file() and previous.is_file():
    saved=json.loads(previous.read_text())
    reuse=saved.get('candidate')==commit and hashlib.sha256(archive.read_bytes()).hexdigest()==saved.get('source_sha256')
if not reuse:
    with archive.open('wb') as output:
        p=subprocess.run(['git','-C',str(source),'archive',commit],stdout=output,stderr=subprocess.PIPE,timeout=30)
        assert p.returncode==0,'Candidate archive failed'
    with tarfile.open(archive,'a') as tar:
        for name,directory,_ in deps:tar.add(directory/'include',arcname='third-party/'+name+'/include')
digest=hashlib.sha256(archive.read_bytes()).hexdigest()
remote_archive='/dev/shm/dispatch-full-babd8e0-9deb6eb9-source.tar'
run_jump('cat > '+shlex.quote(remote_archive),input_data=archive.read_bytes(),timeout=90)
node_code=(Path(__file__).parent/'node_prepare.py').read_text()
compile(node_code,'dispatch-node-prepare','exec')
remote=r'''import concurrent.futures,json,shlex,subprocess
node_code=NODE_CODE
digest=DIGEST
archive=ARCHIVE
def prepare(suffix):
 host='7.248.102.'+str(suffix)
 upload=subprocess.run(['scp','-q','-o','BatchMode=yes','-o','ConnectTimeout=5',archive,'root@'+host+':'+archive],capture_output=True,text=True,timeout=60)
 assert upload.returncode==0,'Source transfer failed on '+host
 task='/dev/shm/dispatch-full-babd8e0-9deb6eb9'
 shell='set -e; docker exec megamoe_hzy_p257 mkdir -p '+task+'; docker exec -i megamoe_hzy_p257 sh -c '+shlex.quote('cat > '+task+'/source.tar')+' < '+shlex.quote(archive)+'; docker exec -e DISPATCH_SOURCE_SHA256='+digest+' megamoe_hzy_p257 /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(node_code)
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+host,shell],capture_output=True,text=True,timeout=420)
 if p.returncode:return dict(host=host,status='CPU_PREPARATION_FAILED',exit=p.returncode,details=p.stdout[-2500:],error=p.stderr[-500:])
 return dict(host=host,prepared=json.loads(p.stdout.splitlines()[-1]))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(prepare,[61,62]))
print(json.dumps(dict(npu_started=False,hosts=rows)))
'''.replace('NODE_CODE',repr(node_code)).replace('DIGEST',repr(digest)).replace('ARCHIVE',repr(remote_archive))
compile(remote,'dispatch-full-stage','exec')
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=450))
result.update(candidate=commit,source_sha256=digest,download_tls='Command-local http.sslVerify=false for required GitHub downloads')
Path('dispatch-full-stage-result.json').write_text(json.dumps(result,indent=2))
assert all(row.get('prepared',{}).get('status')=='HOST_BUILD_PASS' for row in result['hosts']), 'CPU preparation failed; read dispatch-full-stage-result.json for saved per-host evidence'
print(json.dumps(result,ensure_ascii=True))
