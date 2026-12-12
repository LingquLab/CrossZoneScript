"""Compile the pinned EP16 read-pressure implementation on server79 without launching NPU work."""
import argparse,hashlib,json,os,shlex,shutil,subprocess,sys
from pathlib import Path
REVISION='d03723be4fa8170e21ccb8d43aa151b9c20718ea'
HOST='root@90.90.93.79'
OPTIONS=['-o','BatchMode=yes','-o','ConnectTimeout=8','-o','StrictHostKeyChecking=yes']

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text());assert args==dict(host=HOST,revision=REVISION)
    base=Path(__file__).resolve().parent.parent/'shared24'
    work=Path.cwd()/'ep16-read-pressure-native-build-1';assert not work.exists(),'build entry already attempted; read saved evidence before another execution'
    work.mkdir()
    (work/'stage.py').write_bytes((base/'stage.py').read_bytes())
    (work/'build.sh').write_bytes((base/'build.sh').read_bytes())
    stageargs=work/'stage-args.json'
    stageargs.write_text(json.dumps(dict(host=HOST,revision=REVISION,qualification='',tail_diagnostics=False)))
    run=subprocess.run([sys.executable,str(work/'stage.py'),'--args-file',str(stageargs)],cwd=work,capture_output=True,timeout=2200)
    (work/'stage.stdout.log').write_bytes(run.stdout);(work/'stage.stderr.log').write_bytes(run.stderr)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    root='/root/ubx-ep16-urma-'+REVISION[:12]
    code='''import hashlib,json,sys
from pathlib import Path
p=Path(sys.argv[1]);revision=sys.argv[2]
def read(name):
 q=p/name
 return q.read_text().strip() if q.is_file() else None
status=read('build-status.txt');built=read('build-revision')
artifacts={}
for name in ('dispatch-build/ubx_dispatch_ep16.o','dispatch-build/ubx_dispatch_hardware_ep16','dispatch-build/libubx_dispatch_host.so','runtime-install/lib/libtile-comm.so'):
 q=p/name
 if q.is_file():artifacts[name]=hashlib.sha256(q.read_bytes()).hexdigest()
log=p/'build.log';lines=log.read_text(errors='replace').splitlines() if log.is_file() else []
errors=[line[:280] for line in lines if 'error:' in line or 'CMake Error' in line][-8:]
print(json.dumps(dict(build_status=status,build_revision=built,build_mode=read('build-mode'),artifacts=artifacts,errors=errors),separators=(',',':')))
'''
    probe=subprocess.run([ssh,*OPTIONS,HOST,shlex.join(['python3','-I','-',root,REVISION])],input=code.encode(),capture_output=True,timeout=45)
    (work/'build-state.stdout.log').write_bytes(probe.stdout);(work/'build-state.stderr.log').write_bytes(probe.stderr)
    assert probe.returncode==0,'build receipt read failed; inspect saved logs; no NPU launch'
    state=json.loads(probe.stdout)
    passed=run.returncode==0 and state['build_status']=='complete 0' and state['build_revision']==REVISION and state['build_mode']=='full'
    if passed:
        for name in ('dispatch-build/ubx_dispatch_ep16.o','dispatch-build/ubx_dispatch_hardware_ep16','dispatch-build/libubx_dispatch_host.so'):
            assert name in state['artifacts'],'missing native artifact'
        assert not state['errors'],'compiler errors retained in completed build'
    result=dict(host=HOST,revision=REVISION,build_passed=passed,npu_work_launched=False,signals_sent=0,phase='native compile only',evidence=root,**state)
    text=json.dumps(result,separators=(',',':'),ensure_ascii=True);assert len(text.encode())<6500
    print(text)
    return 0 if passed else 10

if __name__=='__main__':raise SystemExit(main())
