"""Bounded host81 MTU alignment, original dcd test, guaranteed MTU restoration."""
import json
import pathlib
import runpy
import sys

HERE=pathlib.Path(__file__).resolve().parent
CHANGE=r'''
import pathlib,json,subprocess,re
ifs=['ens100f0','ens101f0','ens102f0','ens103f0','enP1s104f0','enP1s105f0','enP1s106f0','enP1s107f0']
p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20)
assert p.returncode==0 and len(re.findall(r'Ascend950PR\s*\|\s*OK',p.stdout))==16 and p.stdout.count('No running processes found in NPU')==16,'Host81 not healthy and idle'
record=pathlib.Path('/root/deepep-test-validation/dcd-mtu-6473-once.json')
links=json.loads(subprocess.check_output(['ip','-j','link','show'],text=True));before={d['ifname']:d['mtu'] for d in links if d['ifname'] in ifs};assert len(before)==8 and set(before.values())=={9000}
state={'status':'CLAIMED','before':before,'temporary_mtu':4200,'changed':[]}
with record.open('x') as f:json.dump(state,f)
try:
 for dev in ifs:
  subprocess.run(['ip','link','set','dev',dev,'mtu','4200'],check=True,capture_output=True,timeout=10);state['changed'].append(dev);record.write_text(json.dumps(state))
 ports=[]
 for i in range(8):
  p=subprocess.run(['ibv_devinfo','-d','hrn5_'+str(i)],capture_output=True,text=True,timeout=8);active=[s.strip() for s in p.stdout.splitlines() if 'active_mtu:' in s];ports.append(active);assert p.returncode==0 and active and '(5)' in active[0],'RDMA MTU not aligned to 4096'
 state.update(status='ALIGNED',rdma_active_mtu=ports);record.write_text(json.dumps(state));print(json.dumps(state))
except BaseException:
 for dev in state['changed']:subprocess.run(['ip','link','set','dev',dev,'mtu',str(before[dev])],capture_output=True,timeout=10)
 state['status']='RESTORED_AFTER_PREPARATION_FAILURE';record.write_text(json.dumps(state));raise
'''
RESTORE=r'''
import pathlib,json,subprocess
p=pathlib.Path('/root/deepep-test-validation/dcd-mtu-6473-once.json');d=json.loads(p.read_text())
for dev,mtu in d['before'].items():subprocess.run(['ip','link','set','dev',dev,'mtu',str(mtu)],check=True,capture_output=True,timeout=10)
links=json.loads(subprocess.check_output(['ip','-j','link','show'],text=True));now={x['ifname']:x['mtu'] for x in links if x['ifname'] in d['before']};assert now==d['before'];d['status']='RESTORED';p.write_text(json.dumps(d));print(json.dumps({'mtu_restored':True,'interfaces':now}))
'''

def main():
 sys.path.insert(0,str(HERE))
 base=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'))
 changed=m['remote']('90.90.93.81',CHANGE,150);(base/'dcd-mtu-preparation.json').write_text(json.dumps(changed));print(json.dumps({'mtu_alignment':changed}))
 try:
  source=(HERE/'run_ubx_matrix.py').read_text().replace('for label,rev in specs.SPECS:','for label,rev in specs.SPECS[:1]:').replace('ubx-matrix-run','dcd-mtu-aligned-run').replace("root='/root/deepep-test-validation/ubxmatrix-'","root='/root/deepep-test-validation/dcd-mtu-aligned-'")
  ns={'__name__':'mtu_aligned_matrix','__file__':str(HERE/'run_ubx_matrix.py')};exec(compile(source,'mtu-aligned-matrix.py','exec'),ns);ns['main']()
 finally:
  restored=m['remote']('90.90.93.81',RESTORE,120);(base/'dcd-mtu-restoration.json').write_text(json.dumps(restored));print(json.dumps(restored))

if __name__=='__main__':main()
