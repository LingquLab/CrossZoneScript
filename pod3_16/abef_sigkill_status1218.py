"""只读检查58/59失败时间窗口的SIGKILL/OOM线索及当前资源；不重跑用例。"""
import json
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_abef_ep16')

NODE = '''import datetime,json,pathlib,re,resource,shutil,subprocess as sp
root=pathlib.Path('/home/cyj/combine32-compare');case=root/'sentinel-16p-bs256-pod3abef1218-tokenmajor-perf-mte'
pids=set();signals=[];errors=[]
paths=list(case.glob('node*/*.log'))[:4]+list((root/'logs').glob('sentinel-16p-bs256-pod3abef1218-tokenmajor-perf-mte*'))[:2]
for path in paths:
 for line in path.read_text(errors='replace').splitlines():
  pids.update(int(value) for value in re.findall(r'(?:Terminating|Sending|Killing) process (\\d+)',line,re.I))
  if 'terminated with signal' in line:
   match=re.search(r'process (\\d+) terminated with signal (SIG[A-Z]+)',line)
   if match and match.groups() not in signals:signals.append(match.groups())
  if any(word in line.lower() for word in ('out of memory','cannot allocate memory','no space left on device','resource temporarily unavailable')):
   errors.append(line.strip()[:220])
memory={}
for line in pathlib.Path('/proc/meminfo').read_text().splitlines():
 key=line.split(':')[0]
 if key in ('MemTotal','MemAvailable','Shmem','SwapTotal','SwapFree'):memory[key+'_bytes']=int(line.split()[1])*1024
groups=[]
for entry in pathlib.Path('/proc/self/cgroup').read_text().splitlines():
 hierarchy,controllers,relative=entry.split(':',2)
 if hierarchy=='0':
  base=pathlib.Path('/sys/fs/cgroup');path=base/relative.lstrip('/')
  if not path.exists():path=base
  for parent in [path,*path.parents][:4]:
   if not parent.is_relative_to(base):continue
   record={}
   for name in ('memory.max','memory.current','memory.peak','memory.events','memory.events.local','pids.max','pids.current'):
    file=parent/name
    if file.is_file():record[name]=file.read_text().strip()[:400]
   if record:groups.append(record)
 elif 'memory' in controllers.split(','):
  path=pathlib.Path('/sys/fs/cgroup/memory')/relative.lstrip('/')
  record={}
  for name in ('memory.limit_in_bytes','memory.usage_in_bytes','memory.max_usage_in_bytes','memory.failcnt','memory.oom_control'):
   file=path/name
   if file.is_file():record[name]=file.read_text().strip()[:400]
  if record:groups.append(record)
events=[];journal_status='unavailable'
try:
 result=sp.run(['journalctl','-k','--since','2026-12-18 06:45:00 UTC','--until','2026-12-18 06:47:00 UTC','--no-pager','-o','json'],capture_output=True,text=True,timeout=15)
 journal_status='read' if result.returncode==0 else 'unavailable'
 for line in result.stdout.splitlines():
  try:row=json.loads(line)
  except json.JSONDecodeError:continue
  message=str(row.get('MESSAGE',''))
  if not re.search(r'out of memory|oom-kill|oom killer|oom_reaper|memory cgroup out of memory|killed process',message,re.I):continue
  victim=re.search(r'Killed process (\\d+) \\(([^)]+)\\)',message,re.I)
  record=dict(timestamp_usec=row.get('__REALTIME_TIMESTAMP'),oom_related=True)
  if victim:record.update(victim_pid=int(victim.group(1)),victim_process=victim.group(2)[:50],matches_saved_job_pids=int(victim.group(1)) in pids)
  events.append(record)
except (OSError,sp.TimeoutExpired):pass
shm=shutil.disk_usage('/dev/shm')
print(json.dumps(dict(node=node,checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
 saved_sibling_worker_pids=sorted(pids),saved_termination_signals=signals,saved_resource_errors=errors[:4],
 current_host_memory=memory,current_host_shm=dict(total_bytes=shm.total,free_bytes=shm.free),
 current_cgroup_context=groups,current_limits={name:list(resource.getrlimit(getattr(resource,name))) for name in ('RLIMIT_AS','RLIMIT_NPROC','RLIMIT_MEMLOCK')},
 journal_status=journal_status,oom_events_in_failure_window=events[-8:],
 resource_snapshot_is_current_diagnostic_context=True,new_npu_tests=0,processes_stopped=0)),flush=True)
'''


def main():
    driver.OUTPUT = OUTPUT
    source = 'import concurrent.futures as cf,json,shlex,subprocess as sp\n'
    source += 'opts=' + repr(OPTS) + '\nnode_source=' + repr(NODE) + '\n'
    source += '''def one(node):
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input='node='+str(node)+'\\n'+node_source,capture_output=True,text=True,timeout=50)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'ABEF_SIGKILL_EVIDENCE_UNAVAILABLE'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='ABEF_SIGKILL_SAVED_EVIDENCE',nodes=nodes,new_npu_tests=0,tests_reexecuted=False,processes_stopped=0)),flush=True)
'''
    code, rows = driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                               source=source, timeout=80, label='abef-sigkill-evidence')
    assert code == 0 and len(rows) == 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
