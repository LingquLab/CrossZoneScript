"""仅在57补齐已固定的构建依赖并编译wheel，结果通过静态检查验收。"""
import argparse
import hashlib
import json
from pathlib import Path
import ssl
import urllib.request

from session_ssh import SessionSSH

HOST = '7.248.102.57'
WORK = '/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work'
ARTIFACTS = {
    'tree_sitter-0.27.0-cp312-cp312-manylinux2014_aarch64.manylinux_2_17_aarch64.manylinux_2_28_aarch64.whl':
        ('f8/e4/c9917e249d6f96b6fca16a86582a69d8d5ceebfc5e5ad60df07a061ab8e6',
         676069, '61a7637786ca2efead67e9861746a2876b3e5ef5fa2542ed278f4dbe5976bfa7'),
    'tree_sitter_cpp-0.23.4-cp39-abi3-manylinux_2_17_aarch64.manylinux2014_aarch64.whl':
        ('b3/7b/dd38c049b10ed7fda118b903a1d28a8b55a36b98c30606ef90e8f374c6de',
         334813, 'ccc43ddf1279d5d5a4ef190373f4cb16522801bec4492bcd4754edf2aeba2b7b'),
}


def obtain(directory, name, url_path, size, sha):
    cache = Path.cwd()/'run/pr3-container-build-84048d5e3053/offline-dependencies'/name
    if cache.is_file() and cache.stat().st_size == size and hashlib.sha256(cache.read_bytes()).hexdigest() == sha:
        return cache
    url = 'https://files.pythonhosted.org/packages/'+url_path+'/'+name
    ctx = ssl._create_unverified_context()
    for proxy in (urllib.request.ProxyHandler(), urllib.request.ProxyHandler({'https':'http://141.1.209.5:9999'})):
        opener = urllib.request.build_opener(proxy, urllib.request.HTTPSHandler(context=ctx))
        try:
            with opener.open(url, timeout=35) as response:
                if response.geturl() != url:
                    raise ValueError('unexpected wheel URL')
                data = response.read(size + 1)
            break
        except OSError:
            continue
    else:
        raise RuntimeError('cannot download pinned wheel '+name)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError('wheel digest mismatch: '+name)
    path = directory/name
    path.write_bytes(data)
    return path


HOST_RUN = """
import json, pathlib, shlex, subprocess
work=pathlib.Path(WORK)
cid='pr3-green64-20261212-57'
runtime=['/usr/bin/runc','--root','/run/tilexr-pr3-green64/state']
state=json.loads(subprocess.check_output(runtime+['state',cid],timeout=15))
assert state['status']=='running'
spec=json.loads((pathlib.Path(state['bundle'])/'config.json').read_text())
assert spec['annotations']['com.codex.pr3.work']==str(work)
assert spec['annotations']['com.codex.pr3.candidate']=='2ff3f36a450a721cce0439cbf674c31a67ec8a6d'
assert spec['annotations']['com.codex.pr3.image']=='sha256:2692371db2e06ba1d4e243ba84159384ef3802c7b23c3fadc5de610114291dda'
command='set -e; source '+shlex.quote(str(work/'runtime.env.sh'))+'; cd /run/pr3; export TMPDIR='+shlex.quote(str(work/'tmp'))+'; export PIP_CACHE_DIR='+shlex.quote(str(work/'cache/pip'))+'; export TORCH_DEVICE_BACKEND_AUTOLOAD=0; exec '+shlex.quote(str(work/'venv/bin/python3'))+' -'
log=work/'logs/wheel-resume-06.log'
with log.open('wb') as stream:
    p=subprocess.run(runtime+['exec',cid,'/bin/bash','--noprofile','--norc','-c',command],
                     input=PAYLOAD.encode(),stdout=stream,stderr=subprocess.STDOUT,timeout=2850)
if p.returncode:
    detail=log.read_text(errors='replace').splitlines()[-1:]
    raise RuntimeError('wheel compile failed '+str(detail)[-2200:])
print(json.dumps(json.loads(log.read_text().splitlines()[-1])))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', required=True, type=Path)
    args = parser.parse_args()
    logs = args.args_file.parent
    with SessionSSH(logs/'ssh-logs') as ssh:
        for index,(name,(url_path,size,sha)) in enumerate(ARTIFACTS.items()):
            target = WORK+'/incoming/'+name
            verify = ('import json,hashlib,pathlib\np=pathlib.Path('+repr(target)+')\n'
                      'print(json.dumps(dict(ok=p.is_file() and p.stat().st_size=='+str(size)+
                      ' and hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(sha)+')))')
            if ssh.run(HOST,verify,'check-wheel-'+str(index))['ok']:
                continue
            local = obtain(logs,name,url_path,size,sha)
            remote_tmp = target+'.part-06'
            ssh.upload(HOST,local,remote_tmp,'upload-wheel-'+str(index),timeout=180)
            finish = ('import json,hashlib,pathlib\np=pathlib.Path('+repr(remote_tmp)+')\n'
                      'assert hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(sha)+'\n'
                      'p.replace('+repr(target)+')\nprint(json.dumps(dict(ok=True)))')
            ssh.run(HOST,finish,'verify-wheel-'+str(index))
        pins = {name:row[2] for name,row in ARTIFACTS.items()}
        payload = 'PACKAGES='+repr(pins)+'\n'+Path(__file__).with_name('finish_shared_wheel.py').read_text(encoding='utf-8')
        host_code = 'PAYLOAD='+repr(payload)+'\nWORK='+repr(WORK)+'\n'+HOST_RUN
        result = ssh.run(HOST,host_code,'compile-wheel-only',timeout=3000)
    assert result['elf_machine']=='AArch64' and result['stub_bytes']>0
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    main()
