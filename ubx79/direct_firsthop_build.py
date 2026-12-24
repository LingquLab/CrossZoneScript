import hashlib
import json
import pathlib
import shlex
import subprocess
import sys
import tarfile

REVISION = '7dd29904341387f8c7843930e70ad662de212dda'
STAGE = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
SERVER = 'root@90.90.93.79'
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']
REMOTE_SCRIPT = "\nimport hashlib,json,os,pathlib,subprocess,signal,sys\nroot=pathlib.Path(sys.argv[1]); old=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')\nmanifest=json.loads((root/'deployment.json').read_text())\nfor name,digest in manifest['files'].items():\n assert hashlib.sha256((root/'source'/name).read_bytes()).hexdigest()==digest,'Uploaded source bytes differ from commit: '+name\nassert json.loads((old/'source-revisions.json').read_text())['urma']=='637d55d2186abbfd1b74edcc604b715dcec20df2'\nassert json.loads((old/'source-revisions.json').read_text())['clock']=='3c7195b5fc8bc1584fcb05f891bc32d07e359dff'\nfresh=json.loads((old/'fresh-rootinfo-latest.json').read_text()); assert fresh['hardware_verified']\nassert pathlib.Path(fresh['rootinfo']).is_file()\ndata=json.loads(pathlib.Path(fresh['rootinfo']).read_text())\nrank_map={r['device_id']:r for r in data['rank_list']}\nassert set(rank_map)==set(range(16)) and all(rank_map[i]['local_id']==i for i in range(16)),'Expected logical-to-device identity map unavailable'\ntopo=json.loads(pathlib.Path(data['topo_file_path']).read_text())\nlinks={}\nfor edge in topo['edge_list']:\n if edge.get('link_type')!='PEER2PEER': continue\n a,b=edge['local_a'],edge['local_b']\n links[a,b]=edge['local_a_ports'][0]; links[b,a]=edge['local_b_ports'][0]\nroutes=[]\nfor i in range(16):\n entries=[e for level in rank_map[i]['level_list'] for e in level['rank_addr_list'] if e['addr_type']=='EID']\n ports={port:j for j,e in enumerate(entries) for port in e['ports']}\n clos=[j for j,e in enumerate(entries) if len(e['ports'])==4]\n assert len(clos)==1\n mesh=[ports[links[i,j]] for j in range(i//4*4,i//4*4+4) if j!=i]\n assert len(set(mesh))==3 and clos[0] not in mesh\n routes.append(dict(device=i,clos_eid_index=clos[0],mesh_eid_indices=mesh))\n(root/'verified-route-map.json').write_text(json.dumps(routes,indent=2))\nprint(json.dumps({'verified_logical_devices':list(range(16)),'mesh_peer_eids_distinct':True,'clos_four_port_per_device':True}),flush=True)\ne=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)\nassert e.returncode==0\nenv=dict(v.split('=',1) for v in e.stdout.decode().split(chr(0)) if '=' in v)\nstatus={}\ndef run(stage,args,timeout):\n status[stage]='RUNNING'; (root/'build-status.json').write_text(json.dumps(status))\n log=root/(stage+'.log')\n with log.open('wb') as out:\n  p=subprocess.Popen(args,env=env,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)\n  try: code=p.wait(timeout=timeout)\n  except subprocess.TimeoutExpired:\n   os.killpg(p.pid,signal.SIGTERM)\n   try: p.wait(timeout=5)\n   except subprocess.TimeoutExpired: os.killpg(p.pid,signal.SIGKILL); p.wait()\n   code=124\n status[stage]=code; (root/'build-status.json').write_text(json.dumps(status))\n print(json.dumps({'stage':stage,'exit':code,'log':str(log)}),flush=True)\n if code:\n  sys.stderr.write(log.read_text(errors='replace')[-2300:]); raise SystemExit(code)\nrelease=root/'source/dispatch/stage1'\n# 复用上轮从绿区上传并实机验证的私有依赖；核验运行时和两补丁，不覆盖已有安装。\nprevious=pathlib.Path('/root/ubx79-shared18-db0d952-0i6DpZPH')\nruntime=json.loads((previous/'private-runtime.json').read_text())\nassert runtime['revision']=='637d55d2186abbfd1b74edcc604b715dcec20df2'\nassert runtime['sha256']=='b4cbfd2d1566d57c510f9c9ce1f5f511cb51490ed54bf15480e58c3fbbd8cb41'\nassert hashlib.sha256(pathlib.Path(runtime['library']).read_bytes()).hexdigest()==runtime['sha256']\ninstall=pathlib.Path(runtime['library']).parent.parent\n(root/'private-runtime.json').write_text(json.dumps(runtime,indent=2))\nbuild=root/'build' \nrun('configure',['cmake','-S',str(release),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DTILEXR_URMA_INSTALL='+str(install),'-DUBX_CLOCK_TILEXR_SOURCE='+str(old/'TileXR-clock'),'-DUBX_CLOCK_TILEXR_INSTALL='+str(old/'clock-install')],120)\nrun('compile',['cmake','--build',str(build),'-j4'],420)\nartifacts={}\nfor name in ['ubx_ep16_mixed','ubx_ep16_mixed.o','ubx_clock_calibrate','ubx_clock_wait.o']:\n p=build/name; assert p.is_file(); artifacts[name]=hashlib.sha256(p.read_bytes()).hexdigest()\nassert artifacts['ubx_ep16_mixed.o']=='7bd202ddbd199c8fd35ed896839292d94463ff26c7b9c1a1d4549c72ef87456d','Shuffle must not change device kernel'\n(root/'build-artifacts.json').write_text(json.dumps(artifacts,indent=2))\nprint(json.dumps({'build_passed':True,'revision':manifest['revision'],'workspace':str(root),'artifact_sha256':artifacts,'fresh_rootinfo':fresh['rootinfo'],'private_runtime':runtime}),flush=True)"

def run(argv, timeout=120, cwd=None):
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    with (STAGE / 'direct-firsthop48-build.log').open('a', encoding='utf-8') as log:
        log.write(p.stdout + p.stderr)
    if p.returncode:
        raise RuntimeError(f'{argv[0]} exited {p.returncode}: {p.stderr[-2000:]}')
    return p.stdout


def main():
    repo = STAGE / 'UBX-direct-firsthop48-7dd2990'
    run(['git', 'init', str(repo)], 20)
    remote_url=subprocess.run(['git','-C',str(repo),'remote','get-url','origin'],capture_output=True,text=True)
    if remote_url.returncode==0:
        run(['git','-C',str(repo),'remote','set-url','origin','https://github.com/Choasp/UBX.git'],20)
    else:
        run(['git','-C',str(repo),'remote','add','origin','https://github.com/Choasp/UBX.git'],20)
    run(['git', '-C', str(repo), 'fetch', '--depth=1', 'origin', REVISION], 150)
    run(['git', '-C', str(repo), 'checkout', '--detach', 'FETCH_HEAD'], 30)
    assert run(['git', '-C', str(repo), 'rev-parse', 'HEAD']).strip() == REVISION
    package = STAGE / 'direct-firsthop48-source.tar'
    # 禁用 Windows 工作树换行转换，确保上传文件与 Git blob 完全一致。
    run(['git', '-C', str(repo), '-c', 'core.autocrlf=false', 'archive', '--format=tar',
         '-o', str(package), REVISION], 60)
    files = {}
    for name in run(['git','-C',str(repo),'ls-tree','-r','--name-only',REVISION,'dispatch/stage1'],30).splitlines():
        blob = subprocess.check_output(['git', '-C', str(repo), 'show', REVISION + ':' + name], timeout=20)
        files[name] = hashlib.sha256(blob).hexdigest()
    with tarfile.open(package) as contents:
        for name, digest in files.items():
            assert hashlib.sha256(contents.extractfile(name).read()).hexdigest() == digest
    remote = run(SSH + [SERVER, 'mktemp -d /root/ubx79-direct-firsthop48-7dd2990-XXXXXXXX'], 20).strip()
    assert remote.startswith('/root/ubx79-direct-firsthop48-7dd2990-') and '\n' not in remote
    state = {'remote': remote, 'revision': REVISION, 'files': files}
    (STAGE / 'direct-firsthop48-raattach-deploy-state.json').write_text(json.dumps(state))
    (STAGE / 'deployment.json').write_text(json.dumps(state))
    (STAGE / 'direct-firsthop48-build.py').write_bytes(REMOTE_SCRIPT.encode())
    run(['scp', '-q', '-o', 'BatchMode=yes', 'direct-firsthop48-source.tar', 'deployment.json', 'direct-firsthop48-build.py',
         SERVER + ':' + remote + '/'], 120, STAGE)
    run(SSH + [SERVER, 'mkdir ' + shlex.quote(remote + '/source') + ' && tar -xf ' +
               shlex.quote(remote + '/direct-firsthop48-source.tar') + ' -C ' + shlex.quote(remote + '/source')], 60)
    print(json.dumps({'source_fetched_in_green_then_uploaded': True, 'revision': REVISION,
                      'server_workspace': remote, 'source_hashes_checked': len(files)}), flush=True)
    p = subprocess.run(SSH + [SERVER, 'python3 -u ' + shlex.quote(remote + '/direct-firsthop48-build.py') +
                             ' ' + shlex.quote(remote)], capture_output=True, text=True, timeout=650)
    (STAGE / 'direct-firsthop48-build-output.log').write_text(p.stdout + p.stderr, encoding='utf-8')
    print(p.stdout[-12000:])
    if p.returncode:
        sys.stderr.write(p.stderr[-2400:])
    raise SystemExit(p.returncode)


if __name__ == '__main__':
    main()
