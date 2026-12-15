"""Fetch exact candidate on green PC, build offline, deploy to existing containers."""
import base64
import hashlib
import json
from pathlib import Path
import shlex
import sys

# common must resolve to this directory before the older modules extend sys.path.
import common
sys.path.append(str(common.REPO / 'podc_dataflag_compare'))
import source_archive
from transport import run, ssh_program

BUILD_HOST = '7.248.102.61'

INSTALL = r'''import base64,hashlib,json,os,pathlib,subprocess,tarfile
root=pathlib.Path(ROOT_VALUE);container=CONTAINER_VALUE
p=subprocess.run(['docker','inspect',container],capture_output=True,text=True,timeout=15)
assert p.returncode==0,'Existing container unavailable'
item=json.loads(p.stdout)[0];assert item['State']['Running'] and item['HostConfig']['NetworkMode']=='host'
p=subprocess.run(['docker','exec',container,'bash','-c','test -f /usr/local/Ascend/cann-9.3.0.P257/set_env.sh && test -x /usr/local/Ascend/cann-9.3.0.P257/bin/bisheng'],capture_output=True,text=True,timeout=15)
assert p.returncode==0,'Required existing CANN unavailable'
root.mkdir(parents=True,exist_ok=True)
assert os.statvfs(root).f_bavail*os.statvfs(root).f_frsize>UNPACKED_VALUE+512*1024*1024,'Task tmpfs capacity insufficient'
files=RUNTIME_FILES_VALUE
write='import base64,hashlib,pathlib\nr=pathlib.Path('+repr(str(root/'runtime'))+');r.mkdir(parents=True,exist_ok=True)\n'
write+='for name,item in '+repr(files)+'.items():\n data=base64.b64decode(item["data"]);assert hashlib.sha256(data).hexdigest()==item["sha256"];(r/name).write_bytes(data)\n'
p=subprocess.run(['docker','exec','-i',container,'python3','-B','-'],input=write,capture_output=True,text=True,timeout=25);assert p.returncode==0,p.stderr[-900:]
for branch,record in BUILDS_VALUE.items():
 archive=root/(branch+'-prepared.tar.gz');assert hashlib.sha256(archive.read_bytes()).hexdigest()==record['archive_sha256']
 probe='import pathlib,hashlib;p=pathlib.Path('+repr(str(archive))+');print(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "missing")'
 p=subprocess.run(['docker','exec',container,'python3','-B','-c',probe],capture_output=True,text=True,timeout=20);assert p.returncode==0
 if p.stdout.strip()!=record['archive_sha256']:
  p=subprocess.run(['docker','cp',str(archive),container+':'+str(archive)],capture_output=True,text=True,timeout=60);assert p.returncode==0
extract=r"""import hashlib,json,pathlib,tarfile
root=pathlib.Path(ROOT_VALUE)
for branch,record in BUILDS_VALUE.items():
 archive=root/(branch+'-prepared.tar.gz');assert hashlib.sha256(archive.read_bytes()).hexdigest()==record['archive_sha256']
 ready=root/branch/'jit/prepared.json'
 if ready.is_file():
  assert json.loads(ready.read_text())['extension_sha256']==record['native_sha256'];continue
 with tarfile.open(archive) as source:
  for m in source:
   p=pathlib.Path(m.name);assert not p.is_absolute() and '..' not in p.parts and p.parts[0]==branch and not m.islnk()
   if m.issym():assert m.linkname.startswith('/usr/local/Ascend/cann-9.3.0.P257/')
  source.extractall(root,filter='fully_trusted')
print('{}')
"""
p=subprocess.run(['docker','exec','-i',container,'python3','-B','-'],input=extract,capture_output=True,text=True,timeout=120);assert p.returncode==0,p.stderr[-1500:]
p=subprocess.run(['docker','exec',container,'bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'runtime/verify_server.py')],capture_output=True,text=True,timeout=170)
assert p.returncode==0,'Offline verify failed: '+p.stderr[-1800:]
result=json.loads(p.stdout);assert result['pass_'] and result['npu_initialized'] is False
print(json.dumps(dict(**result,container=container,container_id=item['Id'])))
'''


def build_source(files):
    return r'''import base64,fcntl,hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);root.mkdir(parents=True,exist_ok=True)
assert not (root/'once.json').exists(),'Campaign already accepted'
with open('/tmp/faststart-32c881e-offline-948612e9.lock','a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 (root/'build').mkdir(exist_ok=True)
 write='import base64,hashlib,pathlib\nr=pathlib.Path('+repr(str(root/'build'))+');r.mkdir(parents=True,exist_ok=True)\n'
 write+='for name,item in '+repr(FILES_VALUE)+'.items():\n data=base64.b64decode(item["data"]);assert hashlib.sha256(data).hexdigest()==item["sha256"];(r/name).write_bytes(data)\n'
 source=root/'faststart-source.tar.gz'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','root@HOST_VALUE','mkdir -p '+str(root)],capture_output=True,text=True,timeout=20);assert p.returncode==0
 p=subprocess.run(['scp','-o','BatchMode=yes',str(source),'root@HOST_VALUE:'+str(source)],capture_output=True,text=True,timeout=100);assert p.returncode==0
 wrapper='import json,subprocess\n'
 wrapper+='p=subprocess.run('+repr(['docker','exec','-i','deepep_test','python3','-B','-'])+',input='+repr(write)+',capture_output=True,text=True,timeout=30)\nassert p.returncode==0,p.stderr[-900:]\n'
 wrapper+='p=subprocess.run('+repr(['docker','exec','deepep_test','mkdir','-p',str(root)])+',capture_output=True,text=True,timeout=15)\nassert p.returncode==0\n'
 probe='import hashlib,pathlib;p=pathlib.Path('+repr(str(source))+');print(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "missing")'
 wrapper+='p=subprocess.run('+repr(['docker','exec','deepep_test','python3','-B','-c',probe])+',capture_output=True,text=True,timeout=20)\nassert p.returncode==0\n'
 wrapper+='if p.stdout.strip()!='+repr(hashlib.sha256(source.read_bytes()).hexdigest())+':\n p=subprocess.run('+repr(['docker','cp',str(source),'deepep_test:'+str(source)])+',capture_output=True,text=True,timeout=80);assert p.returncode==0,p.stderr[-900:]\n'
 cmd='. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && export CCC_OVERRIDE_OPTIONS="+-U__cpp_concepts" && exec python3 -B '+str(root/'build/build_server.py')
 wrapper+='p=subprocess.run('+repr(['docker','exec','deepep_test','bash','-c',cmd])+',capture_output=True,text=True,timeout=4000)\nassert p.stdout.strip(),p.stderr[-1600:]\nprint(p.stdout)\n'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@HOST_VALUE','python3 -B -'],input=wrapper,capture_output=True,text=True,timeout=4140)
 assert p.returncode==0,p.stderr[-2000:]
 build=json.loads(p.stdout);(root/'build-state.json').write_text(json.dumps(build,indent=2))
 if build['pass_']:
  for record in build['branches']:
   path=root/(record['branch']+'-prepared.tar.gz')
   code='import json,pathlib,subprocess\np=pathlib.Path('+repr(str(path))+')\nif not p.is_file():\n q=subprocess.run(["docker","cp","deepep_test:"+str(p),str(p)],capture_output=True,text=True,timeout=100);assert q.returncode==0,q.stderr[-800:]\nprint("{}")'
   p=subprocess.run(['ssh','-T','-o','BatchMode=yes','root@HOST_VALUE','python3 -B -'],input=code,capture_output=True,text=True,timeout=120);assert p.returncode==0,p.stderr[-1200:]
   p=subprocess.run(['scp','-o','BatchMode=yes','root@HOST_VALUE:'+str(path),str(path)],capture_output=True,text=True,timeout=100);assert p.returncode==0,p.stderr[-1000:]
   assert hashlib.sha256(path.read_bytes()).hexdigest()==record['archive_sha256']
 print(json.dumps(build))
'''.replace('ROOT_VALUE', repr(common.ROOT)).replace('FILES_VALUE', repr(files)).replace('HOST_VALUE', BUILD_HOST)


def deployment_source(build, runtime):
    builds = {r['branch']: r for r in build['branches']}
    unpacked = sum(r['unpacked_bytes'] for r in build['branches'])
    install = INSTALL.replace('ROOT_VALUE', repr(common.ROOT)).replace(
        'BUILDS_VALUE', repr(builds)).replace('RUNTIME_FILES_VALUE', repr(runtime)).replace(
        'UNPACKED_VALUE', repr(unpacked))
    return r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import base64,hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);assert not (root/'once.json').exists()
(root/'runtime').mkdir(exist_ok=True)
runtime=RUNTIME_FILES_VALUE
for n,item in runtime.items():
 data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];(root/'runtime'/n).write_bytes(data)
def one(host):
 try:
  port=PORTS_VALUE[host]
  p=subprocess.run(['ssh','-T','-p',str(port),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'mkdir -p '+str(root)],capture_output=True,text=True,timeout=20);assert p.returncode==0,p.stderr[-700:]
  for branch in COMMITS_VALUE:
   path=root/(branch+'-prepared.tar.gz')
   p=subprocess.run(['scp','-P',str(port),'-o','BatchMode=yes',str(path),'root@'+host+':'+str(path)],capture_output=True,text=True,timeout=100);assert p.returncode==0,p.stderr[-700:]
  code=INSTALL_VALUE.replace('CONTAINER_VALUE',repr(CONTAINERS_VALUE[host]))
  p=subprocess.run(['ssh','-T','-p',str(port),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=420);assert p.returncode==0,p.stderr[-2000:]
  return dict(host=host,**json.loads(p.stdout))
 except Exception as exc:return dict(host=host,pass_=False,error_type=type(exc).__name__,error=str(exc)[-2200:])
with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
valid={n['host'] for n in nodes if n['pass_']}
groups={g:h for g,h in GROUPS_VALUE.items() if set(h)<=valid}
ok=any(len(set(a+b))==8 for a in groups.values() for b in groups.values())
state=dict(stage='faststart_v2_64p_offline_ready',pass_=ok,commits=COMMITS_VALUE,world=64,batch_sizes=[256,512,1024],
 nodes=nodes,prepared_groups=groups,npu_initialized=False,occupancy_checked=False,resources_reserved=False,
 source_modified=False,runtime_jit_compilation=False,build=BUILD_VALUE,
 runtime_hashes={n:d['sha256'] for n,d in runtime.items()},observed_at_utc=datetime.now(timezone.utc).isoformat())
(root/'offline-state.json').write_text(json.dumps(state,indent=2))
exported=dict(state);exported['prepared_group_count']=len(groups);exported.pop('prepared_groups')
print(json.dumps(exported))
'''.replace('ROOT_VALUE', repr(common.ROOT)).replace('RUNTIME_FILES_VALUE', repr(runtime)).replace(
        'PORTS_VALUE', repr(common.PORTS)).replace('INSTALL_VALUE', repr(install)).replace(
        'CONTAINERS_VALUE', repr(common.CONTAINERS)).replace('HOSTS_VALUE', repr(common.HOSTS)).replace(
        'GROUPS_VALUE', repr(common.GROUPS)).replace('COMMITS_VALUE', repr(common.COMMITS)).replace('BUILD_VALUE', repr(build))


def main():
    common.WORK.mkdir(parents=True, exist_ok=True)
    source_archive.WORK = common.WORK
    state = dict(stage='source_fetch', pass_=False, commits=common.COMMITS, npu_initialized=False)
    try:
        archive = source_archive.source_archive('faststart', common.COMMITS['faststart'])
        files = common.encode(common.build_files())
        data = archive.read_bytes();digest = hashlib.sha256(data).hexdigest()
        target = common.ROOT + '/faststart-source.tar.gz'
        upload = 'import pathlib,sys,hashlib,json\np=pathlib.Path('+repr(target)+');p.parent.mkdir(parents=True,exist_ok=True);d=sys.stdin.buffer.read();assert hashlib.sha256(d).hexdigest()=='+repr(digest)+';p.write_bytes(d);print("{}")'
        run([ssh_program(), '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-p', '8120',
             'root@7.221.134.132', 'python3 -B -c ' + shlex.quote(upload)], 120, input=data)
        state = common.jump(build_source(files), 4200)
        common.save('build-state.json', state)
        if state['pass_']:
            state = common.jump(deployment_source(state, common.encode(common.runtime_files())), 2100)
    except Exception as exc:
        state.update(pass_=False, error_type=type(exc).__name__, error=str(exc)[-2200:])
    common.save('offline-state.json', state)
    payload = json.dumps(state);assert len(payload.encode()) < 60000
    print(payload)
    return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
