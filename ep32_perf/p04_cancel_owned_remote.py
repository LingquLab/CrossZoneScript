"""Cancel only P04-owned live processes; preserve all run evidence. No experiment launch."""
import datetime,json,os,pathlib,signal,subprocess,time
BASE=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e7ce3dfa60e3-host79-v1')
TILE='/root/tilexr-build-validation/ep16-deepep-input-08449b908978-host79-v1'
def snapshot():
 result={}
 for proc in pathlib.Path('/proc').iterdir():
  if not proc.name.isdigit():continue
  try:
   text=(proc/'stat').read_text();fields=text[text.rfind(')')+2:].split()
   result[int(proc.name)]=dict(ppid=int(fields[1]),start=fields[19],state=fields[0],cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace'))
  except (OSError,ValueError,IndexError):pass
 return result
rows=snapshot();roots=[]
for pid,row in rows.items():
 if pid==os.getpid() or row['state']=='Z':continue
 cmd=row['cmd']
 if (str(BASE)+'/P04-' in cmd) or (str(BASE) in cmd and 'test_ep16_preready_diagnostic.py' in cmd) or TILE in cmd:
  roots.append(pid)
owned=set(roots)
while True:
 more={pid for pid,row in rows.items() if row['ppid'] in owned and pid!=os.getpid()}
 if more<=owned:break
 owned|=more
sent=[]
def alive_owned():
 now=snapshot()
 return [pid for pid in owned if pid in now and now[pid]['start']==rows[pid]['start'] and now[pid]['state']!='Z']
for pid in sorted(alive_owned(),reverse=True):
 try:os.kill(pid,signal.SIGTERM);sent.append(dict(pid=pid,signal='TERM'))
 except ProcessLookupError:pass
until=time.monotonic()+15
while alive_owned() and time.monotonic()<until:time.sleep(.25)
for pid in alive_owned():
 try:os.kill(pid,signal.SIGKILL);sent.append(dict(pid=pid,signal='KILL'))
 except ProcessLookupError:pass
if owned:time.sleep(.5)
remaining=alive_owned()
p=subprocess.run(['/usr/bin/python3',str(BASE/'check_npu_status.py'),str(BASE/'env_list.json'),'--wait-timeout','0'],capture_output=True,text=True,timeout=45)
try:occupancy=json.loads(p.stdout)
except ValueError:occupancy={}
result=dict(status='P04_CANCELLED_NO_OWNED_PROCESS' if not remaining else 'P04_STOP_INCOMPLETE',observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),owned_root_pids_before=roots,owned_process_count_before=len(owned),signals=sent,remaining_owned_pids=remaining,post_idle=occupancy.get('safe_to_use') is True and p.returncode==0,occupancy_probe_exit=p.returncode,other_tasks_untouched=True,no_build_no_experiment_no_retry=True,logs_preserved=True)
print(json.dumps(result,separators=(',',':')))
if remaining:raise SystemExit(1)
