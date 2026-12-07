"""Fetch pinned archives on green, upload to .188, build the bandwidth worker."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

REVISION = '5a53ef3e4ee6beb1b1687a7605415e757bc22afd'
URMA = '637d55d2186abbfd1b74edcc604b715dcec20df2'
ROOT = '/root/ubx-mem512-' + REVISION[:12]
HOST = 'root@90.90.93.188'
OPTIONS = ['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file')
    parser.parse_args()
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.is_file() else shutil.which('ssh')
    scp=str(win.with_name('scp.exe')) if win.is_file() else shutil.which('scp')
    log=Path('urma188-stage.log')
    def call(argv, timeout=120, payload=None):
        result=subprocess.run(argv,input=payload,capture_output=True,timeout=timeout)
        with log.open('ab') as out:
            out.write(result.stdout); out.write(result.stderr)
        if result.returncode: raise RuntimeError('command failed, see local stage log')
        return result.stdout
    def remote(command, timeout=120, payload=None):
        return call([ssh,*OPTIONS,HOST,command],timeout,payload)
    # A build receipt distinguishes a previous completed upload/build from a fresh action.
    state=remote('test ! -f '+ROOT+'/build-status.txt || cat '+ROOT+'/build-status.txt').decode().strip()
    if state:
        assert state=='complete 0', 'prior build requires evidence inspection'
        print(json.dumps(dict(built=True,revision=REVISION,root=ROOT,reused=True)))
        return
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        work=Path(temp).resolve()
        archives=[]
        def archive(name,url,revision,paths=()):
            repo=work/(name+'-git')
            call(['git','init','--quiet',str(repo)])
            call(['git','-c','http.https://github.com/.sslVerify=false','-C',str(repo),'fetch','--no-tags','--depth=1',url,revision],240)
            assert call(['git','-C',str(repo),'rev-parse','FETCH_HEAD']).decode().strip()==revision
            target=work/(name+'.tar.gz')
            call(['git','-C',str(repo),'archive','--format=tar.gz','--output',str(target),revision,*paths])
            archives.append(target)
        archive('source','https://github.com/LingquLab/TileXR.git',REVISION,('dispatch/dispatch-release', 'src/include'))
        archives.append(Path(__file__).with_name('host-limit.patch'))
        bundle=work/'bundle.tar'
        with tarfile.open(bundle,'w') as out:
            for path in archives: out.add(path,arcname=path.name)
        digest=hashlib.sha256(bundle.read_bytes()).hexdigest()
        remote('mkdir -p '+ROOT)
        call([scp,*OPTIONS,str(bundle),HOST+':'+ROOT+'/bundle.tar'],240)
        remote('bash -s -- '+ROOT+' '+digest,1000,Path(__file__).with_name('build.sh').read_bytes().replace(b'\r\n',b'\n'))
    print(json.dumps(dict(built=True,revision=REVISION,host_limit_patch="four-rank-512",root=ROOT)))

if __name__=='__main__': main()
