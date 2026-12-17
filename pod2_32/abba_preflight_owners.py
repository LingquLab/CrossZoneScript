"""Attribute occupied NPU PIDs to saved preflight images without stopping them."""
import shlex

import abba_pushonly as abba
import tilexr1216_ep16 as driver
from preload_build import OPTS


NODE = r'''
import json,os,pathlib,re,subprocess as sp
deferred=__DEFERRED__
root=deferred+'/rootfs' if deferred else None
devices=[];pids=set()
for device in range(8):
 try:
  r=sp.run(['timeout','-k','1s','7s','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
  found=sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)',r.stdout)})
  devices.append(dict(device=device,pids=found,exit_code=r.returncode));pids.update(found)
 except sp.TimeoutExpired:devices.append(dict(device=device,pids=[],query_timeout=True))
processes=[];image_processes=[]
candidate_pids=set(pids)
if root:
 for folder in pathlib.Path('/proc').iterdir():
  if not folder.name.isdigit():continue
  try:
   if os.readlink(folder/'root').rstrip('/')==root:candidate_pids.add(int(folder.name))
  except (OSError,PermissionError):pass
for pid in sorted(candidate_pids):
 p=pathlib.Path('/proc')/str(pid)
 try:
  command=(p/'cmdline').read_bytes()
  status=dict(line.split(':',1) for line in (p/'status').read_text().splitlines() if ':' in line)
  process_root=os.readlink(p/'root')
  row=dict(pid=pid,name=status['Name'].strip(),ppid=int(status['PPid']),state=status['State'].strip(),
   root_matches_failed_image=bool(root and process_root.rstrip('/')==root),
   preflight_command_marker=b'PUSH_ONLY_DEVICE_PREFLIGHT_OK' in command,
   preflight_import_marker=b'import json,torch,torch_npu' in command)
  if pid in pids:processes.append(row)
  if row['root_matches_failed_image']:image_processes.append(row)
 except (OSError,PermissionError):processes.append(dict(pid=pid,unavailable=True))
print(json.dumps(dict(stage='ABBA_OCCUPANCY_OWNERS',devices=devices,processes=processes,failed_image_processes=image_processes,
 failed_image_directory_exists=bool(deferred and pathlib.Path(deferred).is_dir()))),flush=True)
'''


def main():
    driver.OUTPUT=abba.OUTPUT
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program+='opts='+repr(OPTS)+'\nsource='+repr(NODE)+'\n'
    program+='report=pathlib.Path('+repr(str(abba.REMOTE.parent/'reports/perf'))+')\n'
    program+='''def one(node):
 p=report/('device-preflight-node'+str(node)+'.log')
 text=p.read_text(errors='replace')
 cleanup=[];success=False
 for line in text.splitlines():
  if not line.startswith('{'):continue
  try:row=json.loads(line)
  except json.JSONDecodeError:continue
  success=success or row.get('stage')=='PUSH_ONLY_DEVICE_PREFLIGHT_OK'
  if 'image_cleanup' in row:cleanup.append(row['image_cleanup'])
 assert len(cleanup)==1,'PREFLIGHT_CLEANUP_RECORD_COUNT'
 c=cleanup[0];deferred=c.get('deferred_directory')
 assert not deferred or deferred.startswith('/home/cyj/verified32-sentinel/.image-run.')
 code=source.replace('__DEFERRED__',repr(deferred))
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=120)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(rows)==1,'OWNER_QUERY_FAILED'
 return dict(node=node,success_marker_in_saved_log=success,
  saved_cleanup={key:c.get(key) for key in ('before','after','lazy_detached','retain_directory','deferred_directory')},**rows[0])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,(65,66)))
print(json.dumps(dict(stage='ABBA_PREFLIGHT_OWNER_CHECK',new_npu_tests=0,processes_stopped=0,nodes=rows)),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                            timeout=150,label='preflight-owner-read-only')
    assert code==0 and len(rows)==1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
