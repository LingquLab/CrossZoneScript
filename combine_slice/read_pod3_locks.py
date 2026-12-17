"""Read pod-3 lock files and kernel lock owners without acquiring or releasing locks."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

NODE=r'''
import json,os,pathlib,re
paths={pathlib.Path('/tmp/megamoe-eight-npu.lock')}
paths.update(pathlib.Path('/tmp')/('megamoe-npu-'+str(i)+'.lock') for i in range(8))
discovered=[]
for directory in ['/tmp','/run/lock','/dev/shm']:
 root=pathlib.Path(directory)
 if not root.is_dir():continue
 for p in sorted(root.iterdir()):
  name=p.name.lower()
  if not ('lock' in name or 'lease' in name) or not any(w in name for w in ['npu','resource','megamoe','ascend','pod']):continue
  discovered.append(str(p));paths.add(p)
  if p.is_dir() and not p.is_symlink():
   for child in list(sorted(p.iterdir()))[:16]:
    if child.is_file() and not child.is_symlink():paths.add(child)
locks=[]
for line in pathlib.Path('/proc/locks').read_text().splitlines():
 fields=line.split()
 if '->' in fields:continue
 for index,value in enumerate(fields):
  match=re.fullmatch(r'([0-9a-fA-F]+):([0-9a-fA-F]+):(\d+)',value)
  if match:
   locks.append(dict(device=(int(match[1],16),int(match[2],16)),inode=int(match[3]),pid=int(fields[index-1]),kind=fields[1],mode=fields[index-2]));break
rows=[]
allowed={'owner','owner_id','run_id','task_id','session_id','pid','status','state','created_at','updated_at','expires_at','hostname','host','devices','device_ids','gpus','reason','purpose'}
for p in sorted(paths,key=str)[:40]:
 row=dict(path=str(p),exists=p.exists())
 if p.is_symlink():row['symlink']=True;rows.append(row);continue
 if not p.is_file():rows.append(row);continue
 stat=p.stat();matched=[r for r in locks if r['device']==(os.major(stat.st_dev),os.minor(stat.st_dev)) and r['inode']==stat.st_ino]
 row.update(bytes=stat.st_size,modified_epoch=stat.st_mtime,active_kernel_locks=[])
 for lock in matched:
  holder={k:lock[k] for k in ['pid','kind','mode']}
  try:holder['comm']=(pathlib.Path('/proc')/str(lock['pid'])/'comm').read_text().strip()
  except OSError:holder['comm']=None
  row['active_kernel_locks'].append(holder)
 if 0<stat.st_size<=4096:
  try:
   data=json.loads(p.read_text())
   if isinstance(data,dict):row['metadata']={k:v for k,v in data.items() if k in allowed and isinstance(v,(str,int,float,bool,list,type(None)))}
   else:row['metadata_format']='json_non_object'
  except (OSError,ValueError,UnicodeError):row['metadata_format']='non_json'
 rows.append(row)
print(json.dumps(dict(host='7.248.102.60',pod='pod-3',read_only=True,tests_started=False,lock_operations='read_only_no_flock',discovered_paths=discovered[:20],locks=rows)))
'''
REMOTE=r'''
import json,subprocess
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.60','python3 -'],input=NODE,text=True,capture_output=True,timeout=35)
assert p.returncode==0,'POD3_LOCK_READ_FAILED'
print(json.dumps(json.loads(p.stdout)))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
    root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here))
    spec=importlib.util.spec_from_file_location('pod3_lock_helpers',here/'run.py');helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    result=helper.invoke(args,'NODE='+repr(NODE)+'\n'+REMOTE,50)
    (root/'pod3-resource-lock-read.json').write_text(json.dumps(result))
    encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<15000;print(encoded)


if __name__=='__main__':main()
