"""Fetch exact source/dependencies on Windows, then transfer offline server inputs."""
import concurrent.futures
import hashlib
import json
import pathlib
import subprocess
import sys
import tilexr_ubx_config as cfg
cfg.configure()
from common import HOSTS,SSH_OPTIONS,emit,run,scp

def tssh(script,label,timeout):
    args=['cmd.exe','/d','/c',str(cfg.ARTIFACTS/'tssh/tssh.cmd'),'-C','ep32','-c',str(cfg.ARTIFACTS/'clusters.json'),'-I','--timeout',str(timeout),'--','bash','-s']
    from common import LOGS
    LOGS.mkdir(parents=True,exist_ok=True)
    r=subprocess.run(args,input=script.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout+30)
    (LOGS/(label+'.stdout')).write_bytes(r.stdout);(LOGS/(label+'.stderr')).write_bytes(r.stderr)
    assert r.returncode==0,label+' failed; inspect saved tssh evidence'
    emit({'stage':label,'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[:18000]})

def main():
    a=cfg.ARTIFACTS;a.mkdir(parents=True,exist_ok=False)
    inventory={'version':1,'clusters':{'ep32':{'user':'root','hosts':[{'name':'node'+str(i),'address':host} for i,host in enumerate(HOSTS)]}}}
    (a/'clusters.json').write_text(json.dumps(inventory),encoding='utf-8')
    mirror=a/'tilexr.git'
    run(['git','init','--bare',str(mirror)],'tilexr-init-mirror',30)
    run(['git','-C',str(mirror),'remote','add','origin','https://github.com/LingquLab/TileXR.git'],'tilexr-add-origin',20)
    run(['git','-C',str(mirror),'fetch','--no-recurse-submodules','origin','+refs/heads/UBX-dispatch-rdma-dual-landing:refs/heads/candidate',cfg.RUNTIME],'tilexr-fetch-source',300)
    head=run(['git','-C',str(mirror),'rev-parse','candidate'],'tilexr-head',20).strip();assert head==cfg.SHA,'upstream advanced; inspect identity before deployment'
    (a/'tssh').mkdir()
    for name in ('tssh.py','tssh.cmd'):
        result=subprocess.run(['git','-C',str(mirror),'show',cfg.SHA+':tools/tssh/'+name],capture_output=True,check=True,timeout=30)
        (a/'tssh'/name).write_bytes(result.stdout)
    archives=[]
    for name,revision,repo,subpath in [('source',cfg.SHA,mirror,None),('runtime',cfg.RUNTIME,mirror,None),('spdlog','d5275e3343c4dca4feb9fa772199181509f2a657',None,None),('picojson','25fc213cca61ea22b3c2e4db8def9927562ba5f7',None,None)]:
        if repo is None:
            repo=a/(name+'.git');run(['git','init','--bare',str(repo)],'tilexr-init-'+name,30)
            url='https://github.com/'+('gabime/spdlog.git' if name=='spdlog' else 'kazuho/picojson.git')
            run(['git','-C',str(repo),'fetch','--no-recurse-submodules',url,revision],'tilexr-fetch-'+name,180)
        archive=a/(name+'.tar')
        run(['git','-C',str(repo),'archive','--format=tar','--output='+str(archive),revision],'tilexr-archive-'+name,120)
        archives.append({'name':name,'revision':revision,'file':archive.name,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()})
    manifest={'revision':cfg.SHA,'runtime_revision':cfg.RUNTIME,'archives':archives}
    (a/'inputs.json').write_text(json.dumps(manifest),encoding='utf-8')
    tssh('set -eu\nmkdir -p '+cfg.BASE+'/inputs '+cfg.BASE+'/ops\n','tilexr-server-mkdir',30)
    def upload(host):
        for info in archives:scp(host,a/info['file'],cfg.BASE+'/inputs/'+info['file'],'tilexr-upload-'+info['name']+'-'+host[-2:],240)
        scp(host,a/'inputs.json',cfg.BASE+'/inputs.json','tilexr-upload-manifest-'+host[-2:])
        scp(host,pathlib.Path(__file__).with_name('tilexr_ubx_remote.py'),cfg.BASE+'/ops/tilexr_ubx_remote.py','tilexr-upload-helper-'+host[-2:])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(upload,HOSTS))
    tssh('set -eu\nexec /usr/bin/python3 '+cfg.BASE+'/ops/tilexr_ubx_remote.py prepare\n','tilexr-server-prepare',150)
    emit({'synchronized':True,'revision':cfg.SHA,'runtime_revision':cfg.RUNTIME,'server_base':cfg.BASE,'archives':archives})

if __name__=='__main__':main()
