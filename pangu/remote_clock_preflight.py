"""Read resource and installed-runtime evidence for the SleepAt prototype."""
import json
import os
import pathlib
import shutil

home=pathlib.Path.home()
roots=[home/'tilexr-validation']
roots += [p for p in (home/'work').iterdir() if p.is_dir() and 'tilexr' in p.name.lower()]
libraries=[]
records=[]
visited=0
for root in roots[:8]:
 for current,dirs,files in os.walk(root):
  visited+=1
  dirs[:]=[d for d in dirs if not d.startswith('.') and d not in ('3rdparty','node_modules','__pycache__')]
  if len(pathlib.Path(current).relative_to(root).parts)>=4: dirs[:]=[]
  for name in files:
   path=pathlib.Path(current)/name
   if name.startswith(('libtilexr-diagnostics.so','libtile-comm.so')):
    libraries.append({'path':str(path),'bytes':path.stat().st_size})
   if ('hccl' in name.lower() or 'qualif' in name.lower()) and path.suffix in ('.json','.md'):
    records.append(str(path))
  if visited>=1500: break
 if visited>=1500: break
print(json.dumps({'home':str(home),'tools':{name:shutil.which(name) for name in ['cmake','g++','gcc','make','ninja','ccec','bisheng']},
                  'ascend_home':os.environ.get('ASCEND_HOME_PATH'),'ascend_driver':os.environ.get('ASCEND_DRIVER_PATH'),
                  'library_candidates':libraries[:24],'qualification_record_candidates':records[:15],
                  'inspection_roots':[str(p) for p in roots[:8]]}))
