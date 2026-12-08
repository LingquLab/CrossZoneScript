"""Read-only prerequisites for the two user-selected alternate machines."""
import glob,hashlib,json,subprocess,sys
from pathlib import Path
host=sys.argv[1]
assert host in ('90.90.93.79','90.90.93.188')
base=Path('/root/deepep-build-validation')
configs=[]
for path in sorted(base.glob('*/config.json')) if base.exists() else []:
 try:d=json.loads(path.read_text())
 except (ValueError,OSError):continue
 if d.get('host')==host:configs.append({k:d[k] for k in ('cann','sdk','python','third_party') if k in d})
sdks=[]
paths=[Path(d['sdk']) for d in configs if d.get('sdk')]
paths+=list(base.glob('*/sdk')) if base.exists() else []
for p in dict.fromkeys(paths):
 lib=p/'lib/libshmem.so'
 if not lib.is_file():continue
 defs=list((p/'include').rglob('shmem_def.h'))
 signature=False
 for header in defs[:3]:
  if 'aclshmemx_submit_state_t' in header.read_text(errors='replace'):signature=True
 sdks.append(dict(path=str(p),lib_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),batch_api=signature))
 if len(sdks)>=3:break
cann=[]
for p in [Path('/usr/local/Ascend/cann-9.3.0'),Path('/usr/local/Ascend/cann-9.2.T101')]+list(Path('/usr/local/Ascend/ascend-toolkit').glob('*')):
 if (p/'set_env.sh').is_file() and (p/'bin/bisheng').exists() and str(p) not in cann:cann.append(str(p))
py=[]
for p in [Path('/home/miniforge3/envs/tyf_py311/bin/python'),Path('/root/miniforge3/envs/tyf_py311/bin/python')]+[Path(d['python']) for d in configs if d.get('python')]:
 if p.is_file() and str(p) not in py:py.append(str(p))
donors=[]
for p in [Path(d['third_party']) for d in configs if d.get('third_party')]+list(base.glob('*/source/third-party')):
 if (p/'deep_jit/include').is_dir() and str(p) not in donors:donors.append(str(p))
 if len(donors)>=2:break
health_source=Path(sys.argv[2]).read_text();ns={};exec(compile(health_source,'health.py','exec'),ns)
health=ns['check_cards_idle']()
topo=Path('/etc/hccl_rootinfo.json')
out=dict(host=host,read_only=True,device_launch=False,health=health,cann=cann[:3],sdk=sdks,python=py[:2],third_party=donors,topology=dict(rootinfo=topo.is_file(),virtual_xml=Path('/var/run/ascend-topologyd/virtualTopology.xml').is_file()))
if topo.is_file():out['topology']['sha256']=hashlib.sha256(topo.read_bytes()).hexdigest()
print(json.dumps(out,ensure_ascii=True,separators=(',',':')))
