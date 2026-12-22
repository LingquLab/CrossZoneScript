import hashlib
import json
import pathlib
import shlex
import subprocess
import sys
import tarfile

REVISION = '4f90674f6202d1b1381bbba3c106c8ec950cc588'
STAGE = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
SERVER = 'root@90.90.93.79'
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']
REMOTE_SCRIPT = r'''
import hashlib,json,os,pathlib,subprocess,signal,sys
root=pathlib.Path(sys.argv[1]); old=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
manifest=json.loads((root/'deployment.json').read_text())
for name,digest in manifest['files'].items():
 assert hashlib.sha256((root/'source'/name).read_bytes()).hexdigest()==digest,'Uploaded source bytes differ from commit: '+name
assert json.loads((old/'source-revisions.json').read_text())['urma']=='637d55d2186abbfd1b74edcc604b715dcec20df2'
assert json.loads((old/'source-revisions.json').read_text())['clock']=='3c7195b5fc8bc1584fcb05f891bc32d07e359dff'
fresh=json.loads((old/'fresh-rootinfo-latest.json').read_text()); assert fresh['hardware_verified']
assert pathlib.Path(fresh['rootinfo']).is_file()
e=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
assert e.returncode==0
env=dict(v.split('=',1) for v in e.stdout.decode().split(chr(0)) if '=' in v)
status={}
def run(stage,args,timeout):
 status[stage]='RUNNING'; (root/'build-status.json').write_text(json.dumps(status))
 log=root/(stage+'.log')
 with log.open('wb') as out:
  p=subprocess.Popen(args,env=env,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
  try: code=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try: p.wait(timeout=5)
   except subprocess.TimeoutExpired: os.killpg(p.pid,signal.SIGKILL); p.wait()
   code=124
 status[stage]=code; (root/'build-status.json').write_text(json.dumps(status))
 print(json.dumps({'stage':stage,'exit':code,'log':str(log)}),flush=True)
 if code:
  sys.stderr.write(log.read_text(errors='replace')[-2300:]); raise SystemExit(code)
build=root/'build'; release=root/'source/dispatch/dispatch-release'
run('configure',['cmake','-S',str(release),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DUBX_EP_SIZE=16','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_EP16_FIRST_HOP=ON','-DUBX_BUILD_CLOCK_CALIBRATOR=ON','-DTILEXR_INSTALL='+str(old/'urma-install'),'-DTILEXR_URMA_INSTALL='+str(old/'urma-install'),'-DUBX_CLOCK_TILEXR_SOURCE='+str(old/'TileXR-clock'),'-DUBX_CLOCK_TILEXR_INSTALL='+str(old/'clock-install')],120)
run('compile',['cmake','--build',str(build),'--target','ubx_ep16_first_hop','ubx_clock_calibrate','ubx_clock_wait_kernel','-j4'],420)
artifacts={}
for name in ['ubx_ep16_first_hop','ubx_ep16_first_hop.o','ubx_clock_calibrate','ubx_clock_wait.o']:
 p=build/name; assert p.is_file(); artifacts[name]=hashlib.sha256(p.read_bytes()).hexdigest()
(root/'build-artifacts.json').write_text(json.dumps(artifacts,indent=2))
print(json.dumps({'build_passed':True,'revision':manifest['revision'],'workspace':str(root),'artifact_sha256':artifacts,'fresh_rootinfo':fresh['rootinfo']}),flush=True)
'''


def run(argv, timeout=120, cwd=None):
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    with (STAGE / 'peer-eighteen-build.log').open('a', encoding='utf-8') as log:
        log.write(p.stdout + p.stderr)
    if p.returncode:
        raise RuntimeError(f'{argv[0]} exited {p.returncode}: {p.stderr[-2000:]}')
    return p.stdout


def main():
    repo = STAGE / 'UBX-eighteen-jetties-per-peer'
    run(['git', 'init', str(repo)], 20)
    run(['git', '-C', str(repo), 'remote', 'add', 'origin', 'https://github.com/Choasp/UBX.git'], 20)
    run(['git', '-C', str(repo), 'fetch', '--depth=1', 'origin', REVISION], 150)
    run(['git', '-C', str(repo), 'checkout', '--detach', 'FETCH_HEAD'], 30)
    assert run(['git', '-C', str(repo), 'rev-parse', 'HEAD']).strip() == REVISION
    package = STAGE / 'peer-eighteen-source.tar'
    # 禁用 Windows 工作树换行转换，确保上传文件与 Git blob 完全一致。
    run(['git', '-C', str(repo), '-c', 'core.autocrlf=false', 'archive', '--format=tar',
         '-o', str(package), REVISION], 60)
    files = {}
    for name in ['host/local_sender_launcher.cpp', 'include/ubx/first_hop.h', 'include/ubx/urma_vector_wqe.h',
                 'kernel/ep16_first_hop.cpp', 'tests/hardware/ep16_first_hop.cpp',
                 'tests/hardware/run_ep16_first_hop.py']:
        name = 'dispatch/dispatch-release/' + name
        blob = subprocess.check_output(['git', '-C', str(repo), 'show', REVISION + ':' + name], timeout=20)
        files[name] = hashlib.sha256(blob).hexdigest()
    with tarfile.open(package) as contents:
        for name, digest in files.items():
            assert hashlib.sha256(contents.extractfile(name).read()).hexdigest() == digest
    remote = run(SSH + [SERVER, 'mktemp -d /root/ubx79-peer18-4f90674-XXXXXXXX'], 20).strip()
    assert remote.startswith('/root/ubx79-peer18-4f90674-') and '\n' not in remote
    state = {'remote': remote, 'revision': REVISION, 'files': files}
    (STAGE / 'peer-eighteen-deploy-state.json').write_text(json.dumps(state))
    (STAGE / 'deployment.json').write_text(json.dumps(state))
    (STAGE / 'peer-eighteen-build.py').write_bytes(REMOTE_SCRIPT.encode())
    run(['scp', '-q', '-o', 'BatchMode=yes', 'peer-eighteen-source.tar', 'deployment.json', 'peer-eighteen-build.py',
         SERVER + ':' + remote + '/'], 120, STAGE)
    run(SSH + [SERVER, 'mkdir ' + shlex.quote(remote + '/source') + ' && tar -xf ' +
               shlex.quote(remote + '/peer-eighteen-source.tar') + ' -C ' + shlex.quote(remote + '/source')], 60)
    print(json.dumps({'source_fetched_in_green_then_uploaded': True, 'revision': REVISION,
                      'server_workspace': remote, 'source_hashes_checked': len(files)}), flush=True)
    p = subprocess.run(SSH + [SERVER, 'python3 -u ' + shlex.quote(remote + '/peer-eighteen-build.py') +
                             ' ' + shlex.quote(remote)], capture_output=True, text=True, timeout=650)
    (STAGE / 'peer-eighteen-build-output.log').write_text(p.stdout + p.stderr, encoding='utf-8')
    print(p.stdout[-12000:])
    if p.returncode:
        sys.stderr.write(p.stderr[-2400:])
    raise SystemExit(p.returncode)


if __name__ == '__main__':
    main()
