"""Inspect only RootInfo schema and address encodings; do not initialize an accelerator."""
import json
import os
import pathlib
import re

path=pathlib.Path(os.environ.get('TILEXR_UDMA_ROOTINFO_PATH','/etc/hccl_rootinfo.json'))
obj=json.loads(path.read_text())
devices=[]
def visit(value):
 if isinstance(value,dict):
  if 'device_id' in value: devices.append(value)
  for item in value.values(): visit(item)
 elif isinstance(value,list):
  for item in value: visit(item)
visit(obj)
items=[]
for device in devices:
 addresses=[]
 def scan(value,level=None):
  if isinstance(value,dict):
   if 'net_layer' in value: level=value['net_layer']
   if 'addr' in value:
    address=value['addr']
    addresses.append({'net_layer':level,'addr_type':value.get('addr_type'),
      'encoding':'hex32' if isinstance(address,str) and re.fullmatch('[0-9a-fA-F]{32}',address) else
                 'colon' if isinstance(address,str) and ':' in address else 'other',
      'address_length':len(address) if isinstance(address,str) else None,
      'ports_type':type(value.get('ports')).__name__,'ports':value.get('ports'),
      'keys':list(value)})
   for item in value.values(): scan(item,level)
  elif isinstance(value,list):
   for item in value: scan(item,level)
 scan(device)
 items.append({'device_id':device.get('device_id'),'local_id':device.get('local_id'),
               'keys':list(device),'addresses':addresses})
topo=obj.get('topo_file_path')
if topo is None:
 def find(value):
  if isinstance(value,dict):
   if 'topo_file_path' in value: return value['topo_file_path']
   for child in value.values():
    result=find(child)
    if result is not None: return result
  elif isinstance(value,list):
   for child in value:
    result=find(child)
    if result is not None: return result
 topo=find(obj)
print(json.dumps({'read_only':True,'rootinfo':str(path),'top_keys':list(obj),'version':obj.get('version'),
 'rank_count':obj.get('rank_count'),'topology_path':topo,'topology_exists':bool(topo and pathlib.Path(topo).is_file()),
 'devices':items,'mindcluster_tools':__import__('shutil').which('mindcluster-tools')}))
