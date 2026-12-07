"""备份并更新第一方平台源码，定位HCCL/MPI，备份rootinfo但暂不移除。"""
import concurrent.futures
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tarfile

def main():
    root=Path(PAYLOAD['target'])
    assert root.is_dir() and not root.is_symlink() and os.geteuid()==0
    experiment=root/'run/experiments/a5-ep16-clos-20261207'
    experiment.mkdir(parents=True,exist_ok=True)
    def command(argv,timeout=30):
        p=subprocess.run(list(map(str,argv)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout)
        return p.returncode,p.stdout.decode(errors='replace')
    def occupancy(i):
        rc,text=command(['npu-smi','info','-t','proc-mem','-i',i],10)
        idle=rc==0 and 'No process in device.' in text and not re.search(r'Process id\s*:',text)
        return dict(device=i,idle=idle)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: devices=list(pool.map(occupancy,range(8)))
    assert all(x['idle'] for x in devices),'devices_not_idle'
    package=root/'run/scripts/a5-ep16-clos-20261207/source.tar.gz'
    assert hashlib.sha256(package.read_bytes()).hexdigest()==PAYLOAD['package_sha256']
    backup=experiment/'platform-before.tar.gz'
    assert not backup.exists(),'prior_prepare_requires_receipt_recovery'
    with tarfile.open(backup,'w:gz') as archive:
        for name in PAYLOAD['files']:
            path=root/name
            assert root==path.resolve().parent or root in path.resolve().parents,'unsafe_target'
            assert not path.is_symlink(),'target_symlink'
            if path.exists():
                assert path.is_file(),'target_not_file'
                archive.add(path,arcname=name,recursive=False)
    with tarfile.open(package) as archive:
        for member in archive:
            assert member.isfile() and member.name in PAYLOAD['files']
            data=archive.extractfile(member).read()
            expected=PAYLOAD['files'][member.name]
            assert hashlib.sha256(data).hexdigest()==expected['sha256']
            path=root/member.name
            path.parent.mkdir(parents=True,exist_ok=True)
            temp=path.with_name(path.name+'.deploy-tmp-20261207')
            with temp.open('xb') as outgoing:outgoing.write(data)
            temp.chmod(expected['mode']);os.replace(temp,path)
    for name,expected in PAYLOAD['files'].items():
        assert hashlib.sha256((root/name).read_bytes()).hexdigest()==expected['sha256']
    (root/'.arcvexa').mkdir(exist_ok=True)
    (root/'.arcvexa/deployment.json').write_text(json.dumps(PAYLOAD,indent=2))
    for args in [['--help'],['list'],['hccl','--help']]:
        rc,text=command([sys.executable,'-B',root/'arcvexa',*args]);assert rc==0,'platform_entry_failed'
    state=root/'.arcvexa/conda.json'
    prefix=Path(json.loads(state.read_text())['prefix']) if state.is_file() else None
    prefixes=[prefix,root/'.arcvexa/hccl_test',root/'.arcvexa/legacy-env/util/mpich',Path('/usr/local/mpich'),Path('/opt/mpi')]
    mpi=[]
    for p in prefixes:
        if p and (p/'bin/mpirun').is_file():
            rc,text=command([p/'bin/mpirun','--version']);mpi.append(dict(prefix=str(p),rc=rc,version=text.splitlines()[:4],headers=(p/'include/mpi.h').is_file()))
    cann=Path('/usr/local/Ascend/cann-9.2.0')
    suites=[]
    for p in [root/'.arcvexa/hccl_test',cann/'tools/hccl_test',root/'.arcvexa/legacy-env/cann/cann/tools/hccl_test']:
        if p.is_dir():suites.append(dict(root=str(p),makefile=(p/'Makefile').is_file(),binaries=[f.name for f in (p/'bin').glob('*_test')]))
    info=Path('/etc/hccl_rootinfo.json')
    rootinfo={}
    if info.is_file() and not info.is_symlink():
        copy=experiment/'hccl_rootinfo.json.before'
        assert not copy.exists(),'rootinfo_backup_already_exists'
        shutil.copy2(info,copy)
        digest=hashlib.sha256(info.read_bytes()).hexdigest()
        assert hashlib.sha256(copy.read_bytes()).hexdigest()==digest
        try:
            data=json.loads(info.read_text())
            layers={}
            def walk(value):
                if isinstance(value,dict):
                    for k,v in value.items():
                        if ('layer' in k.lower() or k in ('protocol','net_type','network_type')) and isinstance(v,(int,str,bool)):
                            key=k+'='+str(v)[:70];layers[key]=layers.get(key,0)+1
                        walk(v)
                elif isinstance(value,list):
                    for item in value:walk(item)
            walk(data)
            rootinfo=dict(path=str(info),backup=str(copy),sha256=digest,bytes=info.stat().st_size,top_keys=list(data)[:18],layer_fields=layers)
        except (ValueError,TypeError):rootinfo=dict(path=str(info),backup=str(copy),sha256=digest,bytes=info.stat().st_size,json_parse='unrecognized')
    receipt=dict(status='passed',hostname=socket.gethostname(),commit=PAYLOAD['commit'],verified_files=len(PAYLOAD['files']),platform_backup=str(backup),
                 conda_prefix=str(prefix) if prefix else None,mpi=mpi,hccl_suites=suites,rootinfo=rootinfo,devices=devices,
                 rootinfo_removed=False,npu_tests_started=False)
    (experiment/'prepare.json').write_text(json.dumps(receipt,indent=2))
    print(json.dumps(receipt))

if __name__=='__main__':main()
