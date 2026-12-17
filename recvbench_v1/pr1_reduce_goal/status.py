"""Read the exact goal execution process and saved progress without touching devices."""
import argparse,ctypes,json,time
from ctypes import wintypes
from pathlib import Path


def read(path):
 if not path.is_file():return None
 for attempt in range(3):
  try:return json.loads(path.read_text(encoding='utf-8'))
  except json.JSONDecodeError:
   if attempt==2:raise
   time.sleep(.1)


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=read(p.parse_args().args_file);assert set(args)=={'task'} and args['task'] in ('gpd-prep1','gpd-run1','gpd-run2','gpd-run3','gpd-run4','gpd-run5','gpd-run6','gpd-arch1')
 root=Path.cwd();execution=read(root/'runs'/args['task']/'1/execution/execution.json')
 report=dict(scope='Live native Windows query for the exact goal process and saved controller receipts; no HCCL, locking or NPU calls',execution=execution)
 if execution:
  k=ctypes.WinDLL('kernel32',use_last_error=True)
  k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.OpenProcess.restype=wintypes.HANDLE
  k.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)];k.GetExitCodeProcess.restype=wintypes.BOOL
  k.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)];k.GetProcessTimes.restype=wintypes.BOOL
  k.CloseHandle.argtypes=[wintypes.HANDLE];k.CloseHandle.restype=wintypes.BOOL
  handle=k.OpenProcess(0x1000,False,execution['pid'])
  if handle:
   try:
    exit_code=wintypes.DWORD();assert k.GetExitCodeProcess(handle,ctypes.byref(exit_code))
    created,ended,kernel,user=(wintypes.FILETIME() for _ in range(4))
    assert k.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(ended),ctypes.byref(kernel),ctypes.byref(user))
    started=((created.dwHighDateTime<<32)|created.dwLowDateTime)/10000000.-11644473600.
    identity_matches=abs(started-execution['started'])<10
    report.update(controller_pid=execution['pid'],controller_identity_matches=identity_matches,controller_live=exit_code.value==259 and identity_matches,process_exit_code=exit_code.value)
   finally:k.CloseHandle(handle)
  else:report.update(controller_live=None,query_error=ctypes.get_last_error())
 state=root/'rbp-reduce-goal-control'
 report['goal']=read(state/'goal.json');report['status']=read(state/'status.json');report['schedule']=read(state/'schedule.json')
 prepare=read(state/'prepare-result.json');result=read(state/'candidate-result.json')
 report['prepared']=prepare.get('status') if prepare else None
 if result:
  report['last_result']={key:result.get(key) for key in ('status','attempt','run_name','externally_killed','finished_utc','npu_workload_started')}
  report['nodes']=[dict(host=row['alias'],ssh_exit=row['ssh_exit'],status=(row.get('result') or {}).get('status'),complete_ranks=sum((x.get('progress') or {}).get('stage')=='complete' for x in (row.get('result') or {}).get('ranks',[])),errors=(row.get('result') or {}).get('error_tail',row.get('error_tail',[]))[:2]) for row in result['hosts']]
 history=read(state/'candidate-occupancy.json') or []
 if history:
  latest=history[-1];report.update(checks=len(history),receipt_age_seconds=round(time.time()-latest['utc'],1),all_64_idle=latest['all_64_idle'])
  report['not_idle']=[dict(host=row['alias'],devices=[d['device'] for d in (row.get('result') or {}).get('devices',[]) if d['state']!='idle']) for row in latest['hosts'] if not (row.get('result') or {}).get('all_idle')]
 report['prepare_phases']={name:read(root/'rbp-reduce-prepare'/(name+'-execution.json')) for name in ('build_control','prepare')}
 print(json.dumps(report))
if __name__=='__main__':main()
