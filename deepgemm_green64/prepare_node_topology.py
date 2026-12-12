"""生成当前主机的任务RootInfo，并在任务容器内用固定SDK校验。"""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess

exec(ROOTINFO_FILTER)
local=Path('/run')/('pr3-2ff3f36-green-'+HOST.rsplit('.',1)[1])
topology=local/'topology'
topology.mkdir(exist_ok=True)
root=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs')
comm=root/'opt/pr3/TileXR/source/src/comm'
for name,expected in PARSER_BLOBS.items():
    data=(comm/'udma'/name).read_bytes()
    assert hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==expected
tool=shutil.which('mindcluster-tools') or '/usr/local/bin/mindcluster-tools'
subprocess.run([tool,'rootinfo','--output',str(topology/'raw.json')],cwd=topology,
               env=dict(os.environ,TMPDIR=str(topology)),check=True,capture_output=True,timeout=100)
document=json.loads((topology/'raw.json').read_text())
removed=filter_ipv4(document)
paths=[]


def rebase_topology(value):
    if isinstance(value,dict):
        for key,item in value.items():
            if key=='topo_file_path':
                assert isinstance(item,str)
                paths.append(item)
                value[key]='/run/pr3-topology/topology.json'
            else:
                rebase_topology(item)
    elif isinstance(value,list):
        for item in value:
            rebase_topology(item)


rebase_topology(document)
assert paths and len(set(paths))==1,'RootInfo topology path is missing or inconsistent'
system_topology=Path(paths[0])
assert system_topology.is_absolute() and system_topology.is_file()
shutil.copyfile(system_topology,topology/'topology.json')
pending=topology/'clos.tmp'
pending.write_text(json.dumps(document,ensure_ascii=False)+'\n')
pending.replace(topology/'clos.json')
cpp=ROOTINFO_CPP.replace('if (info.deviceToLocalId.size() != 8) return 2;',
    'if (info.deviceToLocalId.size() != 8) return 2;\n'
    '    std::vector<TileXR::UDMATopologyEdge> edges;\n'
    '    if (!TileXR::LoadUDMATopologyFromPath(info.topoPath, edges, &error)) {std::cerr << error; return 4;}')
compiled=topology/'verify-rootinfo'
compiler=shutil.which('g++') or '/usr/bin/g++'
proc=subprocess.run([compiler,'-std=c++17','-I',str(comm),str(comm/'udma/tilexr_udma_root_info.cpp'),
                     '-x','c++','-','-o',str(compiled)],input=cpp.encode(),capture_output=True,timeout=90)
if proc.returncode:
    raise RuntimeError('RootInfo parser compilation failed: '+proc.stderr.decode(errors='replace')[-900:])
node='pr3-2ff3f36-green-'+HOST.rsplit('.',1)[1]
runtime=['/usr/bin/runc','--root','/run/pr3-portable-state']
state=subprocess.run(runtime+['state',node],capture_output=True,text=True,timeout=15)
executor=runtime+['exec',node] if state.returncode==0 else ['docker','exec',node]
checked=subprocess.run(executor+['/run/pr3-topology/verify-rootinfo','/run/pr3-topology/clos.json'],
                       capture_output=True,text=True,timeout=30)
if checked.returncode:
    raise RuntimeError('RootInfo or topology rejected by fixed SDK: '+checked.stderr[-900:])
rows=[list(map(int,line.split())) for line in checked.stdout.splitlines()]
assert len(rows)==8 and [r[0] for r in rows]==list(range(8))
print(json.dumps(dict(host=HOST,rootinfo=str(topology/'clos.json'),filtered_ipv4=removed,
                      sha256=hashlib.sha256((topology/'clos.json').read_bytes()).hexdigest(),
                      devices_with_six_port_eid=8,topology_verified=True,npu_workloads_started=False)))
