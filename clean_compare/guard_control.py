"""Start/stop only the task's CPU guardians and clean exact-owned test leftovers."""
NODE_START=r'''
import json,os,pathlib,subprocess,time
root='/dev/shm/small-bs-clean-e5b6781b-node'+str(NODE)
base=pathlib.Path('/tmp')/(FAMILY+'-node'+str(NODE));assert not base.exists(),'GUARD_ALREADY_ATTEMPTED'
base.mkdir();script=base/'slot_guard.py';script.write_text(GUARD_SOURCE)
cfg=dict(node=NODE,host='7.248.102.'+str(57+NODE),root=root,guard_dir=str(base),guard_run_id=FAMILY,test_prefix=FAMILY+'-',devices=list(range(8)),exclusive_slot_authorized=True)
config=base/'config.json';config.write_text(json.dumps(cfg))
env=dict(os.environ,MEGAMOE_GUARD_RUN_ID=FAMILY,MEGAMOE_GUARD_ROOT=str(base))
with (base/'guard.log').open('x') as log:
 proc=subprocess.Popen(['python3','-u',str(script),str(config)],env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
metadata=dict(pid=proc.pid,start_time=pathlib.Path('/proc',str(proc.pid),'stat').read_text().rsplit(')',1)[1].split()[19]);(base/'owner.json').write_text(json.dumps(metadata))
deadline=time.monotonic()+12
while time.monotonic()<deadline:
 p=base/'state.json'
 if p.exists():
  state=json.loads(p.read_text())
  if state.get('status')=='RUNNING':print(json.dumps(dict(node=NODE,guardian_started=True,pid=proc.pid)));break
 if proc.poll() is not None:raise AssertionError('GUARD_START_FAILED')
 time.sleep(.2)
else:raise AssertionError('GUARD_READY_TIMEOUT')
'''
NODE_STOP=r'''
import json,os,pathlib,re,signal,time
root='/dev/shm/small-bs-clean-e5b6781b-node'+str(NODE);base=pathlib.Path('/tmp')/(FAMILY+'-node'+str(NODE))
def workers():
 rows=[]
 for p in pathlib.Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0')
   if ('MEGAMOE_TEST_ROOT='+root).encode() in env and any(v.startswith(('MEGAMOE_TEST_RUN_ID='+FAMILY+'-').encode()) for v in env):rows.append((int(p.name),(p/'stat').read_text().rsplit(')',1)[1].split()[19]))
  except (OSError,IndexError):pass
 return rows
for sig in [signal.SIGTERM,signal.SIGKILL]:
 for pid,start in workers():
  if (pid,start) in workers():
   try:os.kill(pid,sig)
   except ProcessLookupError:pass
 if workers():time.sleep(1)
# Lock holders belong to this exact test family; never remove or unlock another job's lock file.
def holders():
 rows=[]
 for owner in pathlib.Path('/tmp').glob(FAMILY+'-a*-node'+str(NODE)+'-lock-owner.json'):
  meta=json.loads(owner.read_text());pid=meta['pid'];tag=meta['run_id']
  if not re.fullmatch(re.escape(FAMILY)+r'-a[1-9][0-9]*',tag):continue
  try:
   proc=pathlib.Path('/proc')/str(pid);cmd=(proc/'cmdline').read_bytes()
   if all(v.encode() in cmd for v in [tag,root,'/tmp/megamoe-eight-npu.lock','MEGAMOE_LOCK_RUN_ID']):rows.append((pid,(proc/'stat').read_text().rsplit(')',1)[1].split()[19]))
  except (OSError,IndexError):pass
 return rows
for pid,start in holders():
 if (pid,start) in holders():
  try:os.kill(pid,signal.SIGTERM)
  except ProcessLookupError:pass
if base.exists():(base/'stop').touch()
def guardian():
 p=base/'owner.json'
 if not p.exists():return None
 row=json.loads(p.read_text());proc=pathlib.Path('/proc')/str(row['pid'])
 try:
  env=(proc/'environ').read_bytes().split(b'\0');start=(proc/'stat').read_text().rsplit(')',1)[1].split()[19]
  return row if row['start_time']==start and ('MEGAMOE_GUARD_RUN_ID='+FAMILY).encode() in env and ('MEGAMOE_GUARD_ROOT='+str(base)).encode() in env else None
 except (OSError,IndexError):return None
end=time.monotonic()+18
while guardian() and time.monotonic()<end:time.sleep(.2)
for sig in [signal.SIGTERM,signal.SIGKILL]:
 row=guardian()
 if row:
  current=guardian()
  if current==row:
   try:os.kill(row['pid'],sig)
   except ProcessLookupError:pass
  time.sleep(1)
state=json.loads((base/'state.json').read_text()) if (base/'state.json').exists() else {}
remaining_holders=holders();locks=pathlib.Path('/proc/locks').read_text().splitlines()
print(json.dumps(dict(node=NODE,owned_remaining=len(workers()),owned_lock_holders_remaining=len(remaining_holders),owned_kernel_locks_remaining=sum(any(str(pid)==s for s in line.split()[4:5]) for line in locks for pid,_ in remaining_holders),guardian_remaining=int(guardian() is not None),guardian_final_state=state.get('status'),intervention_counts=state.get('counts',{}),data_preserved=True)))
'''
REMOTE=r'''
import concurrent.futures,json,os,pathlib,signal,subprocess,time
if ACTION=='stop':
 def controllers():
  rows=[]
  for p in pathlib.Path('/proc').glob('[0-9]*'):
   try:
    env=(p/'environ').read_bytes().split(b'\0')
    if any(v.startswith(('MEGAMOE_CONTROLLER_RUN_ID='+FAMILY+'-').encode()) for v in env):rows.append((int(p.name),(p/'stat').read_text().rsplit(')',1)[1].split()[19]))
   except (OSError,IndexError):pass
  return rows
 for sig in [signal.SIGTERM,signal.SIGKILL]:
  for pid,start in controllers():
   if (pid,start) in controllers():
    try:os.kill(pid,sig)
    except ProcessLookupError:pass
  if controllers():time.sleep(1)
def one(node):
 code='NODE='+str(node)+'\nFAMILY='+repr(FAMILY)+'\nGUARD_SOURCE='+repr(GUARD_SOURCE)+'\n'+NODE_SOURCE
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=45)
  return json.loads(p.stdout) if p.returncode==0 else dict(node=node,error='CONTROL_FAILED')
 except subprocess.TimeoutExpired:return dict(node=node,error='CONTROL_TIMEOUT')
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(action=ACTION,nodes=nodes,ready=all(n.get('guardian_started') for n in nodes) if ACTION=='start' else all(n.get('owned_remaining')==0 and n.get('owned_lock_holders_remaining')==0 and n.get('owned_kernel_locks_remaining')==0 and n.get('guardian_remaining')==0 for n in nodes))))
'''


def code(action,family,source):
    assert action in ['start','stop']
    return 'ACTION='+repr(action)+'\nFAMILY='+repr(family)+'\nGUARD_SOURCE='+repr(source)+'\nNODE_SOURCE='+repr(NODE_START if action=='start' else NODE_STOP)+'\n'+REMOTE
