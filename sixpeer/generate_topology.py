"""Read current local topology through the installed SDK and save a task-private RootInfo."""
import ctypes,hashlib,json,pathlib
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
sdk=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem')
lib=ctypes.CDLL(str(sdk/'lib/libshmem.so'))
fn=lib.topo_addr_info_get_all
fn.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_size_t)];fn.restype=ctypes.c_int
buf=ctypes.create_string_buffer(1024*1024);size=ctypes.c_size_t(len(buf))
assert fn(buf,ctypes.byref(size))==0,'Topology API failed'
data=json.loads(buf.value)
def objects(value,key):
 if isinstance(value,dict):
  if key in value:yield value
  for child in value.values():yield from objects(child,key)
 elif isinstance(value,list):
  for child in value:yield from objects(child,key)
ranks=list(objects(data,'device_id'))
assert len(ranks)==16
assert {int(r['device_id']) for r in ranks}==set(range(16))
assert {int(r['local_id']) for r in ranks}==set(range(16))
for rank in ranks:
 assert int(rank['device_id'])==int(rank['local_id']), 'Nonidentity mapping requires explicit adaptation'
 eids=list(objects(rank,'addr'))
 assert eids and all(isinstance(e['addr'],str) and len(e['addr'])==32 and int(e['addr'],16)!=0 for e in eids)
 assert sum(len(e.get('ports',[]))==4 for e in eids)==1,'Require unique four-port aggregate per device'
topo=next(objects(data,'topo_file_path'))['topo_file_path']
assert pathlib.Path(topo).is_file()
p=root/'rootinfo-current.json'
with p.open('xb') as f:f.write(buf.value)
receipt={'path':str(p),'sha256':hashlib.sha256(buf.value).hexdigest(),'rank_count':16,'four_port_rank_count':16,'driver_topology':topo,'driver_topology_sha256':hashlib.sha256(pathlib.Path(topo).read_bytes()).hexdigest(),'sdk_sha256':hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()}
(root/'rootinfo-current.receipt.json').write_text(json.dumps(receipt,indent=2))
print(json.dumps(receipt))
