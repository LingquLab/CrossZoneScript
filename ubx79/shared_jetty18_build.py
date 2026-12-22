import hashlib
import json
import pathlib
import shlex
import subprocess
import sys
import tarfile

REVISION = 'db0d9527a6897c314f8c2e9a28783b8a10734c84'
STAGE = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
SERVER = 'root@90.90.93.79'
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']
REMOTE_SCRIPT = "\nimport hashlib,json,os,pathlib,subprocess,signal,sys\nroot=pathlib.Path(sys.argv[1]); old=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')\nmanifest=json.loads((root/'deployment.json').read_text())\nfor name,digest in manifest['files'].items():\n assert hashlib.sha256((root/'source'/name).read_bytes()).hexdigest()==digest,'Uploaded source bytes differ from commit: '+name\nassert json.loads((old/'source-revisions.json').read_text())['urma']=='637d55d2186abbfd1b74edcc604b715dcec20df2'\nassert json.loads((old/'source-revisions.json').read_text())['clock']=='3c7195b5fc8bc1584fcb05f891bc32d07e359dff'\nfresh=json.loads((old/'fresh-rootinfo-latest.json').read_text()); assert fresh['hardware_verified']\nassert pathlib.Path(fresh['rootinfo']).is_file()\ne=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)\nassert e.returncode==0\nenv=dict(v.split('=',1) for v in e.stdout.decode().split(chr(0)) if '=' in v)\nstatus={}\ndef run(stage,args,timeout):\n status[stage]='RUNNING'; (root/'build-status.json').write_text(json.dumps(status))\n log=root/(stage+'.log')\n with log.open('wb') as out:\n  p=subprocess.Popen(args,env=env,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)\n  try: code=p.wait(timeout=timeout)\n  except subprocess.TimeoutExpired:\n   os.killpg(p.pid,signal.SIGTERM)\n   try: p.wait(timeout=5)\n   except subprocess.TimeoutExpired: os.killpg(p.pid,signal.SIGKILL); p.wait()\n   code=124\n status[stage]=code; (root/'build-status.json').write_text(json.dumps(status))\n print(json.dumps({'stage':stage,'exit':code,'log':str(log)}),flush=True)\n if code:\n  sys.stderr.write(log.read_text(errors='replace')[-2300:]); raise SystemExit(code)\ndependency=root/'TileXR-shared'; install=root/'urma-shared-install'\ndep=json.loads((root/'dependency-manifest.json').read_text())\nassert dep['revision']=='637d55d2186abbfd1b74edcc604b715dcec20df2'\nfor name,digest in dep['files'].items():\n assert hashlib.sha256((dependency/name).read_bytes()).hexdigest()==digest,'Dependency blob mismatch: '+name\nrelease=root/'source/dispatch/dispatch-release'\nfor patch in ['urma-local-switched.patch','urma-shared-four-port.patch']:\n run('dependency-'+patch,['patch','-d',str(dependency),'-p1','--forward','-i',str(release/'tests/hardware'/patch)],30)\nrun('dependency-configure',['cmake','-S',str(dependency),'-B',str(root/'urma-shared-build'),'-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DTILEXR_BUILD_TESTS=OFF','-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_EP=OFF','-DTILEXR_BUILD_RDMA=ON','-DTILEXR_BUILD_DIAGNOSTICS=OFF','-DCMAKE_INSTALL_PREFIX='+str(install)],120)\nrun('dependency-compile',['cmake','--build',str(root/'urma-shared-build'),'-j4'],480)\nrun('dependency-install',['cmake','--install',str(root/'urma-shared-build')],60)\n# 私有库与补丁哈希绑定本轮结果，绝不覆盖服务器已有安装。\nlibrary=install/'lib/libtile-comm.so'\nassert library.is_file()\n(root/'private-runtime.json').write_text(json.dumps({'revision':dep['revision'],'library':str(library),'sha256':hashlib.sha256(library.read_bytes()).hexdigest(),'patches':{name:hashlib.sha256((release/'tests/hardware'/name).read_bytes()).hexdigest() for name in ['urma-local-switched.patch','urma-shared-four-port.patch']}},indent=2))\nbuild=root/'build' \nrun('configure',['cmake','-S',str(release),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DUBX_EP_SIZE=16','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_EP16_FIRST_HOP=ON','-DUBX_BUILD_CLOCK_CALIBRATOR=ON','-DTILEXR_INSTALL='+str(install),'-DTILEXR_URMA_INSTALL='+str(install),'-DUBX_CLOCK_TILEXR_SOURCE='+str(old/'TileXR-clock'),'-DUBX_CLOCK_TILEXR_INSTALL='+str(old/'clock-install')],120)\nrun('compile',['cmake','--build',str(build),'--target','ubx_ep16_first_hop','ubx_clock_calibrate','ubx_clock_wait_kernel','-j4'],420)\nartifacts={}\nfor name in ['ubx_ep16_first_hop','ubx_ep16_first_hop.o','ubx_clock_calibrate','ubx_clock_wait.o']:\n p=build/name; assert p.is_file(); artifacts[name]=hashlib.sha256(p.read_bytes()).hexdigest()\n(root/'build-artifacts.json').write_text(json.dumps(artifacts,indent=2))\nprint(json.dumps({'build_passed':True,'revision':manifest['revision'],'workspace':str(root),'artifact_sha256':artifacts,'fresh_rootinfo':fresh['rootinfo'],'private_runtime':json.loads((root/'private-runtime.json').read_text())}),flush=True)\n"


def run(argv, timeout=120, cwd=None):
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    with (STAGE / 'peer-shared-jetty18-build.log').open('a', encoding='utf-8') as log:
        log.write(p.stdout + p.stderr)
    if p.returncode:
        raise RuntimeError(f'{argv[0]} exited {p.returncode}: {p.stderr[-2000:]}')
    return p.stdout


def main():
    repo = STAGE / 'UBX-shared-jetty-multipeer'
    run(['git', 'init', str(repo)], 20)
    run(['git', '-C', str(repo), 'remote', 'add', 'origin', 'https://github.com/Choasp/UBX.git'], 20)
    run(['git', '-C', str(repo), 'fetch', '--depth=1', 'origin', REVISION], 150)
    run(['git', '-C', str(repo), 'checkout', '--detach', 'FETCH_HEAD'], 30)
    assert run(['git', '-C', str(repo), 'rev-parse', 'HEAD']).strip() == REVISION
    package = STAGE / 'peer-shared-jetty18-source.tar'
    # 禁用 Windows 工作树换行转换，确保上传文件与 Git blob 完全一致。
    run(['git', '-C', str(repo), '-c', 'core.autocrlf=false', 'archive', '--format=tar',
         '-o', str(package), REVISION], 60)
    files = {}
    for name in ['host/local_sender_launcher.cpp', 'include/ubx/first_hop.h', 'include/ubx/urma_vector_wqe.h',
                 'kernel/ep16_first_hop.cpp', 'tests/hardware/ep16_first_hop.cpp',
                 'tests/hardware/run_ep16_first_hop.py', 'tests/hardware/urma-local-switched.patch',
                 'tests/hardware/urma-shared-four-port.patch']:
        name = 'dispatch/dispatch-release/' + name
        blob = subprocess.check_output(['git', '-C', str(repo), 'show', REVISION + ':' + name], timeout=20)
        files[name] = hashlib.sha256(blob).hexdigest()
    with tarfile.open(package) as contents:
        for name, digest in files.items():
            assert hashlib.sha256(contents.extractfile(name).read()).hexdigest() == digest
    # 依赖及子模块也必须在绿区按固定 Git blob 打包，再通过 SCP 上传。
    dependency_repo = STAGE / 'TileXR-urma'
    dependency_revision = '637d55d2186abbfd1b74edcc604b715dcec20df2'
    run(['git','-C',str(dependency_repo),'fetch','--depth=1','origin',dependency_revision],150)
    archive = STAGE / 'shared-jetty-dependency.tar'
    run(['git','-C',str(dependency_repo),'-c','core.autocrlf=false','archive','--format=tar','--prefix=TileXR-shared/','-o',str(archive),dependency_revision],60)
    dependency_files = {}
    for name in ['src/comm/udma/tilexr_udma_config.cpp','src/comm/udma/tilexr_udma_context.cpp','src/comm/udma/tilexr_udma_transport.cpp']:
        blob = subprocess.check_output(['git','-C',str(dependency_repo),'show',dependency_revision+':'+name],timeout=20)
        dependency_files[name] = hashlib.sha256(blob).hexdigest()
    # 子模块的对象从同一绿区缓存获取，源文件以 archive 导出避免 CRLF 转换。
    for name,pin in [('picojson','25fc213cca61ea22b3c2e4db8def9927562ba5f7'),('spdlog','d5275e3343c4dca4feb9fa772199181509f2a657')]:
        sub = dependency_repo/'3rdparty'/name
        package_part = STAGE/('shared-'+name+'.tar')
        run(['git','-C',str(sub),'-c','core.autocrlf=false','archive','--format=tar','--prefix=TileXR-shared/3rdparty/'+name+'/','-o',str(package_part),pin],60)
        with tarfile.open(archive,'a') as combined, tarfile.open(package_part) as part:
            for member in part:
                combined.addfile(member,part.extractfile(member) if member.isfile() else None)
    (STAGE/'dependency-manifest.json').write_text(json.dumps({'revision':dependency_revision,'files':dependency_files}))
    remote = run(SSH + [SERVER, 'mktemp -d /root/ubx79-shared18-db0d952-XXXXXXXX'], 20).strip()
    assert remote.startswith('/root/ubx79-shared18-db0d952-') and '\n' not in remote
    state = {'remote': remote, 'revision': REVISION, 'files': files}
    (STAGE / 'peer-shared-jetty18-deploy-state.json').write_text(json.dumps(state))
    (STAGE / 'deployment.json').write_text(json.dumps(state))
    (STAGE / 'peer-shared-jetty18-build.py').write_bytes(REMOTE_SCRIPT.encode())
    run(['scp', '-q', '-o', 'BatchMode=yes', 'peer-shared-jetty18-source.tar', 'deployment.json', 'peer-shared-jetty18-build.py', 'shared-jetty-dependency.tar', 'dependency-manifest.json',
         SERVER + ':' + remote + '/'], 120, STAGE)
    run(SSH + [SERVER, 'mkdir ' + shlex.quote(remote + '/source') + ' && tar -xf ' +
               shlex.quote(remote + '/peer-shared-jetty18-source.tar') + ' -C ' + shlex.quote(remote + '/source') + ' && tar -xf ' + shlex.quote(remote + '/shared-jetty-dependency.tar') + ' -C ' + shlex.quote(remote)], 90)
    print(json.dumps({'source_fetched_in_green_then_uploaded': True, 'revision': REVISION,
                      'server_workspace': remote, 'source_hashes_checked': len(files)}), flush=True)
    p = subprocess.run(SSH + [SERVER, 'python3 -u ' + shlex.quote(remote + '/peer-shared-jetty18-build.py') +
                             ' ' + shlex.quote(remote)], capture_output=True, text=True, timeout=1250)
    (STAGE / 'peer-shared-jetty18-build-output.log').write_text(p.stdout + p.stderr, encoding='utf-8')
    print(p.stdout[-12000:])
    if p.returncode:
        sys.stderr.write(p.stderr[-2400:])
    raise SystemExit(p.returncode)


if __name__ == '__main__':
    main()
