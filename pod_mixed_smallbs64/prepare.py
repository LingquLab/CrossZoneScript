"""Deploy existing world64 kernels to complete 32P groups; no device use/build/install."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import mixed_config as cfg
import runtime_files
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

WORK=Path('D:/7_server_check/crose-zone/podc-m128-mixedpods64-948612e9')
ARCHIVE_SHA='bf4e837b0b3260355482fcdd1a830fc2f4d9b7f3ea97b821552c33f80fb883a9'
TARGET_HOSTS=cfg.HOSTS
DEADLINE_ROOT=cfg.ARTIFACT_ROOT

EXTRACT=r'''import base64,hashlib,json,os,pathlib,tarfile
root=pathlib.Path(MIX_ROOT);artifacts=pathlib.Path(ARTIFACT_ROOT);container=CONTAINER_VALUE
for name,expected in FILE_HASHES.items():assert hashlib.sha256((root/'runtime'/name).read_bytes()).hexdigest()==expected,name
archive=root/'m128-prepared.tar.gz';assert hashlib.sha256(archive.read_bytes()).hexdigest()==ARCHIVE_DIGEST
ready=artifacts/'m128/jit/prepared.json'
if not ready.is_file():
 artifacts.mkdir(parents=True,exist_ok=True)
 assert os.statvfs(artifacts).f_bavail*os.statvfs(artifacts).f_frsize>300*1024*1024
 with tarfile.open(archive) as source:
  for m in source:
   name=pathlib.Path(m.name)
   assert not name.is_absolute() and '..' not in name.parts and name.parts[0]=='m128' and not m.islnk()
   if m.issym():assert m.linkname.startswith('/usr/local/Ascend/cann-9.3.0.P257/')
  source.extractall(artifacts,filter='fully_trusted')
data=json.loads(ready.read_text());assert data['world']==64 and data['batch_sizes']==[32,64,128] and len(data['entries'])==8
legacy=pathlib.Path('/home/hzy/test-runs/pr43-m256-m128-64p-20261213/m128/snapshot/deep_gemm/include')
headers={'deep_gemm/clock_align.hpp':'70d94d2c7b23b7a2d4d43ec2b89c8ec01237fd33042ba4897ee99df8d85b0bf3','deep_gemm/common.hpp':'2b97f9683e4d96858b3beee2177af17a78d8ea7af9f92d7e1f8df6e0c79b9bd6','deep_gemm/layout/sym_buffer.hpp':'cd2cb5ec33c47d6bee0638682fac68ca8ce9ee6c261e6f1bc6a19a8fbc0b44ab'}
for name,digest in headers.items():
 target=legacy/name
 if target.exists():assert hashlib.sha256(target.read_bytes()).hexdigest()==digest,'Existing clock dependency differs: '+name
 else:
  content=base64.b64decode(CLOCK_INPUTS[name])
  assert hashlib.sha256(content).hexdigest()==digest,'Clock dependency differs from prepared C reference: '+name
  target.parent.mkdir(parents=True,exist_ok=True)
  with target.open('xb') as stream:stream.write(content)
assert pathlib.Path('/sys/class/net/bond0.700').is_dir(),'Expected HCCL/Gloo network interface missing'
print(json.dumps(dict(pass_=True,npu_initialized=False)))
'''


def source(expected):
    files={name:dict(data=base64.b64encode(code.encode()).decode(),sha256=hashlib.sha256(code.encode()).hexdigest()) for name,code in runtime_files.files().items()}
    install=r'''import base64,hashlib,json,os,pathlib,subprocess
root=pathlib.Path(MIX_ROOT);container=CONTAINER_VALUE;clock_headers=CLOCK_VALUE
p=subprocess.run(['docker','inspect',container],capture_output=True,text=True,timeout=15);assert p.returncode==0
item=json.loads(p.stdout)[0];assert item['Id']==EXPECTED_ID and item['State']['Running'] and item['HostConfig']['NetworkMode']=='host'
p=subprocess.run(['docker','exec',container,'bash','-c','test -f /usr/local/Ascend/cann-9.3.0.P257/set_env.sh && test -x /usr/local/Ascend/cann-9.3.0.P257/bin/bisheng'],capture_output=True,text=True,timeout=15)
assert p.returncode==0,'Target CANN setup script/compiler missing in selected existing container'
assert os.statvfs('/home/hzy').f_bavail*os.statvfs('/home/hzy').f_frsize>350*1024*1024,'Insufficient host space'
(root/'runtime').mkdir(parents=True,exist_ok=True)
for name,entry in FILES.items():
 data=base64.b64decode(entry['data']);assert hashlib.sha256(data).hexdigest()==entry['sha256'];p=root/'runtime'/name
 if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=entry['sha256']:p.write_bytes(data)
archive=root/'m128-prepared.tar.gz';assert hashlib.sha256(archive.read_bytes()).hexdigest()==ARCHIVE_DIGEST
p=subprocess.run(['docker','exec',container,'mkdir','-p',str(root/'runtime')],capture_output=True,text=True,timeout=15);assert p.returncode==0
for path in [archive,*[root/'runtime'/name for name in FILES]]:
 digest=hashlib.sha256(path.read_bytes()).hexdigest()
 probe='import pathlib,hashlib;p=pathlib.Path('+repr(str(path))+');print(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "missing")'
 p=subprocess.run(['docker','exec',container,'python3','-B','-c',probe],capture_output=True,text=True,timeout=15);assert p.returncode==0
 if p.stdout.strip()!=digest:
  p=subprocess.run(['docker','cp',str(path),container+':'+str(path)],capture_output=True,text=True,timeout=40);assert p.returncode==0,p.stderr[-500:]
extract=EXTRACT_SOURCE
extract=extract.replace('CLOCK_INPUTS',repr(clock_headers))
p=subprocess.run(['docker','exec','-i',container,'python3','-B','-'],input=extract,capture_output=True,text=True,timeout=90);assert p.returncode==0,p.stderr[-1000:]
p=subprocess.run(['docker','exec',container,'bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'runtime/verify_server.py')],capture_output=True,text=True,timeout=150)
assert p.returncode==0,'CPU cache/import verification failed: '+p.stderr[-1400:]+' '+p.stdout[-500:]
result=json.loads(p.stdout);assert result['pass_'] and result['npu_initialized'] is False
result.update(container=container,container_id=item['Id'])
print(json.dumps(result))
'''
    hashes={name:entry['sha256'] for name,entry in files.items()}
    extract=EXTRACT.replace('MIX_ROOT',repr(cfg.ROOT)).replace('ARTIFACT_ROOT',repr(cfg.ARTIFACT_ROOT)).replace('CONTAINER_VALUE','None').replace('FILE_HASHES',repr(hashes)).replace('ARCHIVE_DIGEST',repr(ARCHIVE_SHA))
    install=install.replace('MIX_ROOT',repr(cfg.ROOT)).replace('FILES',repr(files)).replace('ARCHIVE_DIGEST',repr(ARCHIVE_SHA)).replace('EXTRACT_SOURCE',repr(extract))
    code=r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import base64,hashlib,json,pathlib,subprocess
root=pathlib.Path(MIX_ROOT);old=pathlib.Path(ARTIFACT_ROOT)
receipt=json.loads((pathlib.Path(DEADLINE_ROOT_VALUE)/'two-hour-campaign-once.json').read_text())
assert datetime.now(timezone.utc)<datetime.fromisoformat(receipt['deadline_utc']),'Original campaign deadline reached'
assert not (root/'benchmark-state.json').exists(),'Inspect existing mixed campaign before replay'
archive=old/'m128-prepared.tar.gz';assert hashlib.sha256(archive.read_bytes()).hexdigest()==ARCHIVE_DIGEST
root.mkdir(parents=True,exist_ok=True)
(root/'original-deadline.json').write_text(json.dumps(receipt,indent=2))
files=FILES_VALUE
clock_probe="import base64,json,pathlib;r=pathlib.Path('/home/hzy/test-runs/pr43-m256-m128-64p-20261213/m128/snapshot/deep_gemm/include');print(json.dumps({n:base64.b64encode((r/n).read_bytes()).decode() for n in ['deep_gemm/clock_align.hpp','deep_gemm/common.hpp','deep_gemm/layout/sym_buffer.hpp']}))"
clock_host='import subprocess;subprocess.run('+repr(['docker','exec','deepep_test','python3','-B','-c',clock_probe])+',check=True,timeout=15)'
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.61','python3 -B -'],input=clock_host,capture_output=True,text=True,timeout=30)
assert p.returncode==0,p.stderr[-800:]
clock_headers=json.loads(p.stdout)
(root/'runtime').mkdir(exist_ok=True)
for name,entry in files.items():
 data=base64.b64decode(entry['data']);assert hashlib.sha256(data).hexdigest()==entry['sha256'];(root/'runtime'/name).write_bytes(data)
def one(host):
 try:
  port=PORTS_VALUE[host];container=CONTAINERS_VALUE[host]
  p=subprocess.run(['ssh','-T','-p',str(port),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'mkdir -p '+str(root)],capture_output=True,text=True,timeout=20);assert p.returncode==0,p.stderr[-600:]
  p=subprocess.run(['scp','-P',str(port),'-o','BatchMode=yes',str(archive),'root@'+host+':'+str(root/'m128-prepared.tar.gz')],capture_output=True,text=True,timeout=75);assert p.returncode==0,p.stderr[-600:]
  code=INSTALL_SOURCE.replace('CONTAINER_VALUE',repr(container)).replace('EXPECTED_ID',repr(EXPECTED_VALUE[host])).replace('CLOCK_VALUE',repr(clock_headers))
  p=subprocess.run(['ssh','-T','-p',str(port),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=330);assert p.returncode==0,p.stderr[-1600:]
  return dict(host=host,**json.loads(p.stdout))
 except Exception as exc:return dict(host=host,pass_=False,error_type=type(exc).__name__,error=str(exc)[-1700:])
with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
ready={n['host'] for n in nodes if n['pass_']}
groups={g:hosts for g,hosts in GROUPS_VALUE.items() if set(hosts)<=ready}
result=dict(stage='mixed_groups_offline_ready',pass_=any(len(set(a+b))==8 for g,a in groups.items() for h,b in groups.items() if g<h),commits={'m128':COMMIT_VALUE},world=64,batch_sizes=[32,64,128],prepared_groups=groups,nodes=nodes,deadline_utc=receipt['deadline_utc'],npu_initialized=False,occupancy_checked=False,source_modified=False,runtime_jit_compilation=False,runtime_hashes={name:e['sha256'] for name,e in files.items()})
(root/'offline-state.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''
    return code.replace('MIX_ROOT',repr(cfg.ROOT)).replace('ARTIFACT_ROOT',repr(cfg.ARTIFACT_ROOT)).replace('DEADLINE_ROOT_VALUE',repr(DEADLINE_ROOT)).replace('ARCHIVE_DIGEST',repr(ARCHIVE_SHA)).replace('FILES_VALUE',repr(files)).replace('PORTS_VALUE',repr(cfg.PORTS)).replace('CONTAINERS_VALUE',repr(cfg.CONTAINERS)).replace('EXPECTED_VALUE',repr(expected)).replace('HOSTS_VALUE',repr(TARGET_HOSTS)).replace('GROUPS_VALUE',repr(cfg.GROUPS)).replace('COMMIT_VALUE',repr(cfg.COMMIT)).replace('INSTALL_SOURCE',repr(install))


def main():
    merged={}
    for filename in ['environment-inventory.json','environment-inventory-b32.json']:
        for row in json.loads((WORK/filename).read_text(encoding='utf-8'))['nodes']:merged[row['host']]=row
    expected={}
    for host in TARGET_HOSTS:
        rows=merged[host]['evidence']['candidates']
        row=next(r for r in rows if r['container']==cfg.CONTAINERS[host])
        assert row['host_import_without_npu'] and row['cann_exists'] and row['packages']['torch']=='2.10.0+cpu'
        expected[host]=row['id']
    result=jump(source(expected),1400)
    (WORK/'mixed-offline-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['pass_'] else 1


if __name__=='__main__':
    raise SystemExit(main())
