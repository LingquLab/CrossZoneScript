import hashlib,json,subprocess,tarfile,time
from pathlib import Path
from transport import find_ssh
host='90.90.93.79'
root='/root/ubx-sixpeer-e5c3f2fc'
donor=find_ssh('90.90.93.188'); target=find_ssh(host)
items={
 'urma-install':'/root/ubx-urma-bandwidth-2f4b8870dc20/urma-install',
 'runtime-install':'/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/runtime-install',
 'clock-install':'/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install',
 'clock-source':'/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-source'}
p=subprocess.run([*target,'mkdir '+root],capture_output=True,timeout=20)
assert p.returncode==0,'Task root must be new; inspect previous effects before retry'
receipts=[]
for name,path in items.items():
 archive=Path('sixpeer-'+name+'.tar')
 with archive.open('xb') as f:
  p=subprocess.run([*donor,'tar --exclude=.git -chf - -C '+path+' .'],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0,'Dependency archive failed: '+name
 digest=hashlib.sha256(archive.read_bytes()).hexdigest()
 with archive.open('rb') as f:
  p=subprocess.run([*target,'mkdir '+root+'/'+name+' && tar -xf - -C '+root+'/'+name],stdin=f,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0,'Dependency extraction failed: '+name
 receipts.append({'name':name,'archive_sha256':digest,'bytes':archive.stat().st_size})
probe=r'''
import pathlib,json
r={}
base=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
r['urma_api_present']=(base/'urma-install/include/tilexr/comm/udma/device/api.h').is_file()
r['clock_kernel_source_present']=(base/'clock-source/src/diagnostics/kernels/clock_sleep_at_kernel.cpp').is_file()
r['clock_revision_marker']=(base/'clock-source/.ubx-clock-revision').read_text().strip() if (base/'clock-source/.ubx-clock-revision').is_file() else None
r['topology_candidates']=[]
for start in ['/etc/hccn.conf','/etc/virtualTopology.xml','/etc/hccl_rootinfo.json','/usr/local/Ascend/driver/tools/ascend_toolkit_install.info']:
 if pathlib.Path(start).is_file():r['topology_candidates'].append(start)
for parent in ['/etc','/usr/local/Ascend/driver','/usr/local/Ascend/driver/tools','/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79']:
 p=pathlib.Path(parent)
 if p.is_dir():r['topology_candidates'] += [str(x) for x in p.iterdir() if any(s in x.name.lower() for s in ['rootinfo','topo'])][:20]
r['shmem_candidates']=[str(x) for x in pathlib.Path('/root/deepep-build-validation').glob('*/source/third-party/shmem/install/shmem/lib/libshmem.so')][:8]
print(json.dumps(r))
assert r['urma_api_present'] and r['clock_kernel_source_present']
'''
p=subprocess.run([*target,'python3 -'],input=probe,text=True,capture_output=True,timeout=30)
Path('sixpeer-dependency-probe.json').write_text(p.stdout)
assert p.returncode==0,'Dependency validation failed; inspect saved probe'
r={'host':host,'root':root,'copies':receipts,'probe':json.loads(p.stdout),'npu_tests_run':False}
Path('sixpeer-dependency-receipt.json').write_text(json.dumps(r,indent=2))
print(json.dumps(r))
