"""Transfer only a pinned baseline's operator source, with no baseline workload."""
import json,os,pathlib,runpy,shlex,shutil,subprocess,tempfile
def stage(host):
    revision='5ec5eaaee3c6375841643bacf5f4ed6568da872a'
    root='/root/ubx-ep16-urma-'+revision[:12]
    folder=pathlib.Path(__file__).resolve().parent
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    r=remote(host,['python3','-c',"import pathlib,sys;print(int((pathlib.Path(sys.argv[1])/'source').is_dir()))",root],timeout=25)
    assert not r.returncode
    if r.stdout.strip()==b'1':return
    with tempfile.TemporaryDirectory(prefix='ubx-baseline-') as work:
        repo=pathlib.Path(work)/'repo';archive=pathlib.Path(work)/'source.tar.gz'
        def call(argv):
            r=subprocess.run(argv,capture_output=True,timeout=180)
            with open('baseline-transfer.log','ab') as log:log.write(r.stdout+r.stderr)
            assert not r.returncode,'baseline source transfer failed, see retained log'
        call(['git','init','-q',str(repo)])
        call(['git','-C',str(repo),'-c','http.version=HTTP/1.1','-c','http.https://github.com/.sslVerify=false','fetch','--no-tags','--depth=1','https://github.com/Choasp/UBX.git',revision])
        call(['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),revision,
              'dispatch/dispatch-release/include','dispatch/dispatch-release/kernel','dispatch/dispatch-release/host'])
        win=pathlib.Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/scp.exe'
        scp=str(win) if win.exists() else shutil.which('scp')
        r=remote(host,['mkdir','-p',root],timeout=25);assert not r.returncode
        call([scp,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','-X','buffer=16384','-X','nrequests=1',str(archive),host+':'+root+'/baseline-source.tar.gz'])
        import hashlib
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        code="""import hashlib,pathlib,sys,tarfile
root=pathlib.Path(sys.argv[1]);archive=root/'baseline-source.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest()==sys.argv[2]
target=root/'source';target.mkdir(exist_ok=False)
with tarfile.open(archive) as tar:
 assert tar.pax_headers['comment']==sys.argv[3]
 tar.extractall(target)
(root/'baseline-source-revision').write_text(sys.argv[3])
"""
        r=remote(host,['python3','-c',code,root,digest,revision],timeout=60);assert not r.returncode
