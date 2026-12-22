import json
import pathlib
import shlex
import subprocess
import tarfile

STAGE = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
SERVER = 'root@90.90.93.79'
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']
REVISIONS = {'urma': '637d55d2186abbfd1b74edcc604b715dcec20df2',
             'clock': '3c7195b5fc8bc1584fcb05f891bc32d07e359dff'}


def run(command, timeout=120, cwd=None):
    result = subprocess.run(command, cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, timeout=timeout)
    with (STAGE / 'prepare.log').open('a', encoding='utf-8') as log:
        log.write(result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError(f'{command[0]} exited {result.returncode}: {result.stderr[-1600:]}')
    return result.stdout


def main():
    bundle = STAGE / 'bundle'
    bundle.mkdir()
    sources = {'UBX': STAGE / 'UBX'}
    for name, revision in REVISIONS.items():
        repo = STAGE / ('TileXR-' + name)
        run(['git', 'init', str(repo)], 20)
        run(['git', '-C', str(repo), 'remote', 'add', 'origin',
             'https://github.com/LingquLab/TileXR.git'], 20)
        run(['git', '-C', str(repo), 'fetch', '--depth=1', 'origin', revision], 180)
        run(['git', '-C', str(repo), 'checkout', '--detach', 'FETCH_HEAD'], 60)
        assert run(['git', '-C', str(repo), 'rev-parse', 'HEAD']).strip() == revision
        run(['git', '-C', str(repo), 'submodule', 'update', '--init', '--depth=1',
             '3rdparty/spdlog', '3rdparty/picojson'], 240)
        sources['TileXR-' + name] = repo
    for name, repo in sources.items():
        destination = bundle / name
        destination.mkdir()
        archive = STAGE / (name + '.tar')
        run(['git', '-C', str(repo), 'archive', '--format=tar', '-o', str(archive), 'HEAD'], 60)
        with tarfile.open(archive) as content:
            content.extractall(destination, filter='data')
        if name != 'UBX':
            for module in ('spdlog', 'picojson'):
                module_archive = STAGE / (name + '-' + module + '.tar')
                run(['git', '-C', str(repo / '3rdparty' / module), 'archive', '--format=tar',
                     '-o', str(module_archive), 'HEAD'], 60)
                with tarfile.open(module_archive) as content:
                    content.extractall(destination / '3rdparty' / module, filter='data')
        if name == 'TileXR-clock':
            (destination / '.ubx-clock-revision').write_text(REVISIONS['clock'] + '\n')
    provenance = {'UBX': run(['git', '-C', str(sources['UBX']), 'rev-parse', 'HEAD']).strip(),
                  **REVISIONS}
    assert provenance['UBX'] == '74a12b68dd199f8116328608b641586f61231299'
    (bundle / 'source-revisions.json').write_text(json.dumps(provenance, indent=2))
    package = STAGE / 'ubx79-sources.tar.gz'
    with tarfile.open(package, 'w:gz') as content:
        for path in bundle.iterdir():
            content.add(path, arcname=path.name)
    remote = run(SSH + [SERVER, 'mktemp -d /root/ubx79-74a12b6-XXXXXXXX'], 20).strip()
    assert remote.startswith('/root/ubx79-74a12b6-') and '\n' not in remote
    run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', package.name,
         SERVER + ':' + remote + '/sources.tar.gz'], 180, STAGE)
    run(SSH + [SERVER, 'tar -xzf ' + shlex.quote(remote + '/sources.tar.gz') +
               ' -C ' + shlex.quote(remote)], 60)
    (STAGE / 'remote-workspace.json').write_text(json.dumps({'remote': remote, 'revisions': provenance}))
    # 仅识别本次目标卡的实际占用 PID；清理前校验进程身份，不使用宽泛 pkill。
    inspect = r'''
import glob,json,os,re,signal,subprocess,time
devices=[0,1,2,3,4,8,12]
found={}
for device in devices:
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
 assert p.returncode==0,p.stderr[-500:]
 if 'No process in device' not in p.stdout:
  pids=[int(value) for value in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
  assert pids,'Unrecognized NPU occupancy'
  for pid in pids: found[pid]=os.path.basename(os.readlink('/proc/'+str(pid)+'/exe'))
for pid,name in found.items():
 assert name=='all_reduce_test', 'Unexpected occupying process '+str(pid)+' '+name
for pid in found:
 try: os.kill(pid,signal.SIGTERM)
 except ProcessLookupError: pass
time.sleep(3)
for pid,name in found.items():
 try:
  if os.path.basename(os.readlink('/proc/'+str(pid)+'/exe'))==name: os.kill(pid,signal.SIGKILL)
 except FileNotFoundError: pass
time.sleep(2)
remaining={}
for device in devices:
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
 remaining[device]={'rc':p.returncode,'idle':'No process in device' in p.stdout,'excerpt':p.stdout[-500:]}
print(json.dumps({'terminated':found,'occupancy':remaining}))
paths=glob.glob('/root/ubx-ep16-urma-79-topology/*rootinfo*')+glob.glob('/root/urma-rootinfo79-vda9LT/*.json')
for path in paths:
 if not os.path.isfile(path): continue
 try:
  obj=json.load(open(path)); entries=[]
  def walk(v):
   if isinstance(v,dict):
    if 'device_id' in v: entries.append({'device_id':v.get('device_id'),'local_id':v.get('local_id')})
    for child in v.values(): walk(child)
   elif isinstance(v,list):
    for child in v: walk(child)
  walk(obj)
  print(json.dumps({'rootinfo':path,'top_level_keys':list(obj)[:15],'devices':entries[:20], 'topo_path':obj.get('topo_path')}))
 except Exception as e: print(json.dumps({'path':path,'error':type(e).__name__}))
print('URMA_LIBRARIES='+json.dumps(glob.glob('/usr/lib64/liburma*')+glob.glob('/usr/local/lib/liburma*')))
'''
    report = run(SSH + [SERVER, 'python3 -c ' + shlex.quote(inspect)], 180)
    assert len(report.encode()) < 16000
    print(json.dumps({'green_stage': str(STAGE), 'server_workspace': remote,
                      'revisions': provenance, 'source_upload_complete': True}))
    print(report)


if __name__ == '__main__':
    main()
