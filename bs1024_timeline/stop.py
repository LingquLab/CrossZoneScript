"""Stop only this BS1024 controller and its tagged NPU workers; preserve all data."""
import argparse,json,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
RUN='bs1024-timeline-e5b6781b-20261214-1'
HOST=r'''
import concurrent.futures,json,os,pathlib,re,signal,subprocess,time
ROOT='/dev/shm/bs1024-timeline-e5b6781b-node'+str(NODE)
def owned():
 rows=[]
 for p in pathlib.Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0')
   if ('MEGAMOE_TEST_RUN_ID='+RUN).encode() not in env or ('MEGAMOE_TEST_ROOT='+ROOT).encode() not in env:continue
   fields=(p/'stat').read_text().rsplit(')',1)[1].split();rows.append((int(p.name),fields[19]))
  except (OSError,ValueError,IndexError):pass
 return rows
before=owned()
for sig in [signal.SIGTERM,signal.SIGKILL,signal.SIGKILL]:
 for pid,start in owned():
  if (pid,start) in owned():
   try:os.kill(pid,sig)
   except ProcessLookupError:pass
 time.sleep(1)
after=owned()
def card(index):
 p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(index)],capture_output=True,text=True,timeout=10)
 ids=[int(v) for v in re.findall(r'(?im)Process id\s*:\s*(\d+)',p.stdout)]
 own=0;other=0;unknown=0
 for pid in ids:
  try:
   env=pathlib.Path('/proc',str(pid),'environ').read_bytes().split(b'\0')
   if ('MEGAMOE_TEST_RUN_ID='+RUN).encode() in env and ('MEGAMOE_TEST_ROOT='+ROOT).encode() in env:own+=1
   else:other+=1
  except FileNotFoundError:pass
  except OSError:unknown+=1
 recognized=bool(ids) or 'No process in device.' in p.stdout or bool(re.search(r'NPU ID\s*:\s*'+str(index)+r'\b',p.stdout))
 return {'card':index,'query_rc':p.returncode,'recognized':recognized,'owned_pids':own,'other_pids_ignored':other,'unknown_pids':unknown}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:cards=list(pool.map(card,range(8)))
print(json.dumps({'node':NODE,'stopped_tagged_processes':len(before),'owned_remaining':len(after),'cards_checked':8,'own_npu_pids':sum(c['owned_pids'] for c in cards),'npu_queries_ok':all(c['query_rc']==0 and c['recognized'] and c['unknown_pids']==0 for c in cards),'other_npu_pids_ignored':sum(c['other_pids_ignored'] for c in cards),'data_preserved':True}))
'''
JUMP=r'''
import concurrent.futures,json,os,pathlib,signal,subprocess,time
assert RUN=='bs1024-timeline-e5b6781b-20261214-1'
def controllers():
 rows=[]
 for p in pathlib.Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0')
   if ('MEGAMOE_CONTROLLER_RUN_ID='+RUN).encode() not in env:continue
   if int(p.name)==os.getpid():raise AssertionError('CLEANUP_INHERITED_CONTROLLER_TAG')
   fields=(p/'stat').read_text().rsplit(')',1)[1].split();rows.append((int(p.name),fields[19]))
  except (OSError,ValueError,IndexError):pass
 return rows
before=controllers()
for sig in [signal.SIGTERM,signal.SIGKILL]:
 for pid,start in controllers():
  if (pid,start) in controllers():
   try:os.kill(pid,sig)
   except ProcessLookupError:pass
 time.sleep(1)
def one(node):
 code='RUN='+repr(RUN)+'\nNODE='+str(node)+'\n'+HOST
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=35)
  return json.loads(p.stdout) if p.returncode==0 else {'node':node,'ssh_rc':p.returncode,'owned_remaining':None}
 except Exception as error:return {'node':node,'error_type':type(error).__name__,'owned_remaining':None}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps({'run_id':RUN,'jump_controllers_stopped':len(before),'jump_controllers_remaining':len(controllers()),'nodes':nodes,'data_preserved':True,'tests_started':False}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'));assert args['run_id']==RUN
 marker=Path.cwd()/'bs1024-timeline-paused.json'
 previous_marker=json.loads(marker.read_text()) if marker.is_file() else {}
 iteration=args.get('driver_iteration',previous_marker.get('driver_iteration',1))
 assert isinstance(iteration,int) and 1<=iteration<=1000,'INVALID_DRIVER_ITERATION'
 marker.write_text(json.dumps({'run_id':RUN,'user_requested_pause':True,'resume_authorized':False,'state':'STOPPING','data_preserved':True}))
 execution=Path.cwd()/'runs/bs1024-timeline-run'/str(iteration)/'execution/execution.json'
 terminal={'EXITED','CANCELLED','TIMED_OUT','NOT_STARTED','START_FAILED'}
 state={}
 for _ in range(10):
  if execution.is_file():state=json.loads(execution.read_text())
  if state.get('status') in terminal:break
  time.sleep(1)
 with tempfile.TemporaryFile() as f:
  f.write(('RUN='+repr(RUN)+'\nHOST='+repr(HOST)+'\n'+JUMP).encode());f.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=f,timeout=55))
 if execution.is_file():state=json.loads(execution.read_text())
 result['driver_iteration']=iteration;result['driver_execution_status']=state.get('status');result['driver_termination_confirmed']=state.get('status') in terminal
 clear=result['jump_controllers_remaining']==0 and len(result['nodes'])==8 and all(n.get('owned_remaining')==0 and n.get('own_npu_pids')==0 and n.get('npu_queries_ok') for n in result['nodes'])
 result['paused']=bool(clear and result['driver_termination_confirmed']);result['resume_authorized']=False
 (Path.cwd()/'bs1024-timeline-stop-report.json').write_text(json.dumps(result))
 marker.write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
 if not result['paused']:raise SystemExit(1)
if __name__=='__main__':main()
