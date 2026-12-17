"""Read saved device-preflight output and task-scoped process/resource state."""
import json
import shlex

import abba_pushonly as abba
import tilexr1216_ep16 as driver
from preload_build import OPTS


NODE = r'''
import json,pathlib,subprocess as sp
recipe='/home/cyj/combine32-compare/pushonlyabba1217/ep16/recipe'
case=pathlib.Path('/home/cyj/combine32-compare/sentinel-16p-bs256-pushonlyabba1217-tokenmajor-perf-mte')
processes=[]
for folder in pathlib.Path('/proc').iterdir():
 if not folder.name.isdigit():continue
 try:
  command=(folder/'cmdline').read_bytes()
  # Avoid matching this read-only probe's own embedded Python source.
  if recipe.encode() not in command or b'PUSH_ONLY_DEVICE_PREFLIGHT_OK' not in command:continue
  if b'ABBA_PREFLIGHT_SAVED_DETAIL' in command:continue
  processes.append(dict(pid=int(folder.name),name=(folder/'comm').read_text().strip()))
 except (OSError,PermissionError):pass
occupancy=[]
for device in range(8):
 r=sp.run(['timeout','7','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=9)
 import re
 state='busy' if re.search(r'Process id\s*:\s*\d+',r.stdout) else 'idle' if r.returncode==0 and 'No process in device.' in r.stdout else 'unknown'
 occupancy.append(state)
print(json.dumps(dict(stage='ABBA_PREFLIGHT_NODE_STATE',matching_preflight_processes=processes,
 occupancy=occupancy,case_exists=case.exists(),rank_records=len(list(case.glob('node*/rank[0-9][0-9].json'))),
 image_mount_count=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()))),flush=True)
'''


def main():
    driver.OUTPUT=abba.OUTPUT
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program+='opts='+repr(OPTS)+'\nsource='+repr(NODE)+'\n'
    program+='report=pathlib.Path('+repr(str(abba.REMOTE.parent/'reports/perf'))+')\n'
    program+='''logs=[]
for node in (65,66):
 p=report/('device-preflight-node'+str(node)+'.log')
 text=p.read_text(errors='replace') if p.is_file() else ''
 lines=text.splitlines()
 selected=[line[:500] for line in lines if any(word in line for word in ('LOCAL_OVERLAY_READY','image_cleanup','RuntimeError:','Error:','Traceback','Permission denied','No space left'))]
 logs.append(dict(node=node,exists=p.is_file(),bytes=p.stat().st_size if p.is_file() else 0,evidence=selected[:8]))
def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(source)],capture_output=True,text=True,timeout=110)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(rows)==1,'READ_ONLY_NODE_QUERY_FAILED'
 return dict(node=node,**rows[0])
with cf.ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(one,(65,66)))
print(json.dumps(dict(stage='ABBA_PREFLIGHT_SAVED_DETAIL',new_npu_tests=0,preflight_reexecuted=False,logs=logs,nodes=states)),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                            timeout=140,label='preflight-read-only')
    assert code==0 and len(rows)==1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
