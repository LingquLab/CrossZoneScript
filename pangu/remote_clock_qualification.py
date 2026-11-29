import json
import pathlib

roots=pathlib.Path.home()/'tilexr-validation'
paths=[roots/'ht-0b9c3322-ep8-1795854347/hccl-result.json',roots/'ht-0b9c3322-ep8-1795854222/hccl-result.json']
allowed={'status','passed','success','devices','mode','command','cann','driver','firmware','soc','rank_size','case',
         'path','environment','machine','hostname','returncode','exit_code','source','revision','tool_version',
         'accelerator_mode','cann_version','driver_version','device_ids','npus','world_size','hccl_test'}
def select(value):
 if isinstance(value,dict):
  return {k:select(v) for k,v in value.items() if k.lower() in allowed}
 if isinstance(value,list): return [select(v) for v in value[:16]]
 return value
records=[]
for path in paths:
 if path.is_file():
  obj=json.loads(path.read_text())
  records.append({'path':str(path),'top_level_keys':list(obj)[:30],'selected_evidence':select(obj)})
print(json.dumps({'read_only':True,'qualification_records':records,'new_hccl_tests_run':False}))
