"""绿区PC获取固定32p候选并生成Git归档，子模块复用已验证镜像。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess

CANDIDATE='0fae66abc27c8ecdd930f4636c8b178e476a3d67'


def prepare(log_dir):
    root=Path('D:/cross_zone/DeepGEMM-Ascend-green32-20261212')
    repo=root/'source.git'
    root.mkdir(exist_ok=True)
    Path(log_dir).mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
    def git(args,label,network=False):
        for i,proxy in enumerate((None,'http://141.1.209.5:9999') if network else (None,)):
            command=['git','-c','http.sslVerify=false','-c','http.version=HTTP/1.1',
                     '-c','http.lowSpeedLimit=1024','-c','http.lowSpeedTime=30','-c','gc.auto=0']
            if proxy:
                command+=['-c','http.proxy='+proxy]
            log=Path(log_dir)/(label+'-'+str(i)+'.log')
            with log.open('wb') as stream:
                child=subprocess.Popen(command+args,env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    rc=child.wait(timeout=180 if network else 60)
                except subprocess.TimeoutExpired:
                    subprocess.run(['taskkill.exe','/PID',str(child.pid),'/T','/F'],
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                    child.wait(timeout=5)
                    rc=124
            if rc==0:
                return log.read_text(encoding='utf-8',errors='replace').strip()
        raise RuntimeError('source '+label+' failed; inspect green-local Git log')
    if not (repo/'HEAD').is_file():
        git(['init','--bare',str(repo)],'init')
        git(['-C',str(repo),'remote','add','origin','https://github.com/LingquLab/DeepGEMM-Ascend.git'],'origin')
    assert git(['-C',str(repo),'remote','get-url','origin'],'check-origin')=='https://github.com/LingquLab/DeepGEMM-Ascend.git'
    found=subprocess.run(['git','-C',str(repo),'cat-file','-e',CANDIDATE+'^{commit}'],
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,
                         creationflags=subprocess.CREATE_NO_WINDOW).returncode==0
    if not found:
        git(['-C',str(repo),'fetch','--depth','1','--no-tags','origin',CANDIDATE],'fetch',True)
    tree=git(['-C',str(repo),'rev-parse',CANDIDATE+'^{tree}'],'tree')
    archive=root/('source-'+CANDIDATE[:12]+'.tar')
    if not archive.is_file():
        temporary=archive.with_suffix('.part')
        git(['-C',str(repo),'archive','--format=tar','--output',str(temporary),CANDIDATE],'archive')
        temporary.replace(archive)
    result=dict(candidate=CANDIDATE,tree=tree,archive=str(archive),bytes=archive.stat().st_size,
                archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    (root/'source-manifest.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    return result
