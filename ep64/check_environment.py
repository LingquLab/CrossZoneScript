"""Read only the eight authorized SSH aliases and their existing deepep_test containers."""
import concurrent.futures
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

HOSTS = ['ep64-' + str(i) for i in range(57, 65)]
NATIVE = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/OpenSSH/ssh.exe'
SSH = str(NATIVE) if NATIVE.is_file() else shutil.which('ssh')
assert SSH, 'SSH executable unavailable'
CONTAINER_ENV = r'''
import importlib, json, os, platform, shutil, subprocess, sys
from pathlib import Path
result={'python':sys.version.split()[0],'python_executable':sys.executable,'machine':platform.machine()}
result['modules']={}
for name in ('torch','torch_npu','tilelang','deep_gemm','setuptools','tree_sitter_cpp'):
    try:
        m=importlib.import_module(name)
        result['modules'][name]={'available':True,'version':getattr(m,'__version__',None),'file':getattr(m,'__file__',None)}
    except Exception as e:
        result['modules'][name]={'available':False,'error_type':type(e).__name__}
result['environment']={k:os.environ.get(k) for k in ('ASCEND_HOME_PATH','ASCEND_TOOLKIT_HOME','HCCL_SOCKET_IFNAME','GLOO_SOCKET_IFNAME')}
result['toolkits']=[str(p.resolve()) for p in Path('/usr/local/Ascend').glob('*') if p.is_dir()][:12]
result['compilers']={}
for name in ('g++','clang++'):
    path=shutil.which(name)
    if not path:continue
    p=subprocess.run([path,'--version'],capture_output=True,text=True,timeout=8)
    test=subprocess.run([path,'-std=c++20','-x','c++','-fsyntax-only','-include','format','/dev/null'],capture_output=True,text=True,timeout=15)
    result['compilers'][name]={'path':path,'version':p.stdout.splitlines()[0] if p.stdout else None,'has_format':test.returncode==0}
result['libdwfl_header']=Path('/usr/include/elfutils/libdwfl.h').is_file()
result['source_checkouts']=[]
for pattern in ('DeepGEMM*','*/DeepGEMM*','*/main/DeepGEMM*'):
    for p in Path('/workspace').glob(pattern):
        if not p.is_dir() or len(result['source_checkouts'])>=8:continue
        q=subprocess.run(['git','-C',str(p),'rev-parse','HEAD'],capture_output=True,text=True,timeout=5)
        if q.returncode==0:result['source_checkouts'].append({'path':str(p),'revision':q.stdout.strip()})
print(json.dumps(result))
'''
HOST_CODE = r'''
import json, subprocess
from pathlib import Path
p=subprocess.run(['ip','-j','-4','addr','show'],capture_output=True,text=True,timeout=8)
interfaces=[]
if p.returncode==0:
    for item in json.loads(p.stdout):
        ips=[a['local'] for a in item.get('addr_info',[]) if a.get('scope')=='global']
        if ips:interfaces.append({'name':item['ifname'],'ipv4':ips})
print(json.dumps({'interfaces':interfaces}))
'''

def call(alias, command, timeout):
    p=subprocess.run([SSH,'-T','-o','BatchMode=yes','-o','PasswordAuthentication=no',
                      '-o','KbdInteractiveAuthentication=no','-o','ConnectTimeout=10',alias,command],
                     capture_output=True,text=True,errors='replace',timeout=timeout)
    log=Path('environment-local');log.mkdir(exist_ok=True)
    stem=alias+'-'+str(len(list(log.glob(alias+'-*.stdout'))))
    (log/(stem+'.stdout')).write_text(p.stdout,encoding='utf-8')
    (log/(stem+'.stderr')).write_text(p.stderr,encoding='utf-8')
    if p.returncode:
        lower=p.stderr.lower()
        state=next((name for token,name in [('permission denied','auth_failed'),('timed out','timeout'),('connection refused','connection_refused'),('host key verification failed','host_key_failed'),('remote host identification has changed','host_key_changed'),('connection closed','connection_closed'),('connection reset','connection_reset')] if token in lower),'command_failed')
        return {'exit':p.returncode,'state':state}
    lines=[s for s in p.stdout.splitlines() if s.startswith('{')]
    return {'exit':0,'result':json.loads(lines[-1])} if lines else {'exit':0,'state':'no_json'}

def one(alias):
    row={'alias':alias}
    try:
        row['network']=call(alias,'python3 -c '+shlex.quote(HOST_CODE),15)
        if row['network']['exit']==0:
            row['container']=call(alias,'docker exec deepep_test python3 -c '+shlex.quote(CONTAINER_ENV),75)
    except subprocess.TimeoutExpired:
        row['state']='timeout'
    return row

def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(one,HOSTS))
    git=shutil.which('git'); access={'available':bool(git)}
    if git:
        try:
            p=subprocess.run([git,'-c','credential.interactive=never','ls-remote','https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git','refs/heads/codex/urma-dispatch-data-as-flag-ep16'],capture_output=True,text=True,timeout=30)
            lines=p.stdout.splitlines()
            access.update(exit=p.returncode,revision=lines[0].split()[0] if lines and p.returncode==0 else None)
        except subprocess.TimeoutExpired:access['state']='timeout'
    report={'read_only':True,'hosts':hosts,'green_git_access':access,'npu_workload_started':False}
    Path('environment-evidence.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
if __name__=='__main__':main()
