"""CPU-only verification/deployment. No installs, compilation, locks or device probes."""
import json
import common

INSTALL = r'''import base64,hashlib,json,os,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);container=CONTAINER_VALUE
p=subprocess.run(['docker','inspect',container],capture_output=True,text=True,timeout=12)
assert p.returncode==0,'Expected existing container unavailable'
item=json.loads(p.stdout)[0]
assert item['State']['Running'] and item['HostConfig']['NetworkMode']=='host'
root.mkdir(parents=True,exist_ok=True)
assert os.statvfs(root).f_bavail*os.statvfs(root).f_frsize>512*1024*1024,'Insufficient task tmpfs capacity'
write='import base64,hashlib,pathlib\nroot=pathlib.Path('+repr(str(root/'runtime'))+');root.mkdir(parents=True,exist_ok=True)\n'
write += 'for name,item in '+repr(FILES_VALUE)+'.items():\n data=base64.b64decode(item["data"]);assert hashlib.sha256(data).hexdigest()==item["sha256"];p=root/name\n if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item["sha256"]:p.write_bytes(data)\n'
p=subprocess.run(['docker','exec','-i',container,'python3','-B','-'],input=write,capture_output=True,text=True,timeout=25)
assert p.returncode==0,'Runtime deployment failed: '+p.stderr[-800:]
p=subprocess.run(['docker','exec',container,'bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'runtime/verify_server.py')],capture_output=True,text=True,timeout=150)
assert p.returncode==0,'Offline verifier failed: '+p.stderr[-1800:]+' '+p.stdout[-300:]
result=json.loads(p.stdout);assert result['pass_'] and result['npu_initialized'] is False
assert result['branches'][0]['native_sha256']=='1f88ebeb21e2378f4425bf86eb8ca325e39d45ba7b988d31deb518506fdceda4'
print(json.dumps(dict(**result,container=container,container_id=item['Id'])))
'''


def source():
    files = common.encoded_files()
    install = INSTALL.replace('ROOT_VALUE', repr(common.ROOT)).replace('FILES_VALUE', repr(files))
    return r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import base64,fcntl,hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE)
root.mkdir(parents=True,exist_ok=True)
assert not (root/'once.json').exists(),'Run already accepted; inspect rather than replay'
with open('/tmp/m128-bs256-repeat-20261215-948612e9-prepare.lock','a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 (root/'runtime').mkdir(exist_ok=True)
 files=FILES_VALUE
 for name,item in files.items():
  data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256']
  (root/'runtime'/name).write_bytes(data)
 def one(host):
  try:
   code=INSTALL_VALUE.replace('CONTAINER_VALUE',repr(CONTAINERS_VALUE[host]))
   p=subprocess.run(['ssh','-T','-p',str(PORTS_VALUE[host]),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=205)
   assert p.returncode==0,p.stderr[-2000:]
   return dict(host=host,**json.loads(p.stdout))
  except Exception as exc:return dict(host=host,pass_=False,error_type=type(exc).__name__,error=str(exc)[-2000:])
 with ThreadPoolExecutor(max_workers=16) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
 valid={n['host'] for n in nodes if n['pass_']}
 groups={name:hosts for name,hosts in GROUPS_VALUE.items() if set(hosts)<=valid}
 feasible=any(len(set(a+b))==8 for a in groups.values() for b in groups.values())
 state=dict(stage='bs256_repeat_offline_ready',pass_=feasible,commits={'m128':COMMIT_VALUE},world=64,batch_sizes=[256],
  nodes=nodes,prepared_groups=groups,npu_initialized=False,occupancy_checked=False,resources_reserved=False,
  source_modified=False,runtime_jit_compilation=False,observed_at_utc=datetime.now(timezone.utc).isoformat(),
  runtime_hashes={name:item['sha256'] for name,item in files.items()})
 (root/'offline-state.json').write_text(json.dumps(state,indent=2))
 print(json.dumps(state))
'''.replace('ROOT_VALUE', repr(common.ROOT)).replace('FILES_VALUE', repr(files)).replace(
        'INSTALL_VALUE', repr(install)).replace('CONTAINERS_VALUE', repr(common.CONTAINERS)).replace(
        'PORTS_VALUE', repr(common.PORTS)).replace('HOSTS_VALUE', repr(common.HOSTS)).replace(
        'GROUPS_VALUE', repr(common.GROUPS)).replace('COMMIT_VALUE', repr(common.cfg.COMMIT))


if __name__ == '__main__':
    result = common.jump(source(), 245)
    common.save('offline-state.json', result)
    print(json.dumps(result))
    raise SystemExit(0 if result['pass_'] else 1)
