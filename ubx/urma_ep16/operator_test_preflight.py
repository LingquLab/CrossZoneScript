"""核对指定测试目录、输入及PCI网卡映射；只保存本次任务配置，不启动NPU。"""
import hashlib
import json
from pathlib import Path
import socket
import sys

root=Path(sys.argv[1]);trial=sys.argv[2];config=json.loads(sys.argv[3])
assert socket.gethostname()=='root-'+config['host'].rsplit('.',1)[1]
for key in ('cann_env','rootinfo','fixture'):
    assert Path(config[key]).is_file(),'missing prerequisite: '+key
assert hashlib.sha256(Path(config['fixture']).read_bytes()).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
rootinfo=json.loads(Path(config['rootinfo']).read_text())
topology_paths=[]
def find_topology(value):
    if isinstance(value,dict):
        if 'topo_file_path' in value:topology_paths.append(value['topo_file_path'])
        for child in value.values():find_topology(child)
    elif isinstance(value,list):
        for child in value:find_topology(child)
find_topology(rootinfo)
assert topology_paths and all(isinstance(path,str) and path for path in topology_paths),'invalid RootInfo'
assert len(set(topology_paths))==1,'ambiguous RootInfo topology'
topology=Path(topology_paths[0])
assert topology.is_file(),'RootInfo topology file missing'
if config['clock_sync']:
    marker=Path(config['clock_source'])/'.ubx-clock-revision'
    assert marker.read_text().strip()=='3c7195b5fc8bc1584fcb05f891bc32d07e359dff'
    assert (Path(config['clock_install'])/'include/tilexr_straggler.h').is_file()
pci_order=['0000:05:00.0','0000:35:00.0','0000:a5:00.0','0000:d5:00.0',
           '0001:05:00.0','0001:35:00.0','0001:a5:00.0','0001:d5:00.0']
by_pci={}
for nic in Path('/sys/class/infiniband').iterdir():
    pci=(nic/'device').resolve().name.lower()
    assert pci not in by_pci,'ambiguous NIC PCI mapping'
    by_pci[pci]=nic
nics=[]
for pci in pci_order:
    nic=by_pci[pci]
    assert not any(character.isspace() for character in nic.name),'invalid NIC name'
    device=(nic/'device').resolve()
    vendor=int((device/'vendor').read_text().strip(),16)
    kind=int((device/'device').read_text().strip(),16)
    assert nic.name.startswith('hrn5_') or (vendor,kind)==(0x19e5,0x0230),'NIC not supported by current NDA backend'
    assert (nic/'ports/1/state').read_text().strip().startswith('4:'),'NIC is not ACTIVE'
    nics.extend([nic.name,nic.name])
target=root/('operator-full-'+trial+'-config.json')
assert not target.exists(),'trial configuration already exists; inspect saved state'
config=dict(config,nics=nics)
target.write_text(json.dumps(config),encoding='utf-8')
print(json.dumps(dict(prerequisites_verified=True,nics=nics,config_path=str(target),
    rootinfo_sha256=hashlib.sha256(Path(config['rootinfo']).read_bytes()).hexdigest()),separators=(',',':')))
