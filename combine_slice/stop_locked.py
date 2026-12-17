"""Pause this task; stop only owned processes. No npu-smi polling or new NPU tests."""
import json,re,sys,tempfile,time
from pathlib import Path
root=Path.cwd();marker=root/'combine-slice-fresh-20261217-paused.json'
marker.write_text(json.dumps({'paused':True,'state':'STOPPING','resume_authorized':False,'user_requested_pause':True}))
receipt=root/'runs/combine-slice-fresh-run/3/execution/script-source.json'
assert json.loads(receipt.read_text())['commit']=='33b2a0f45e1d0c9e58c6866e7ee2c330982b8dee'
sys.path.insert(0,str(receipt.parent/'source/mega_env'));from pod_probe import run_jump
PATTERN=r'combine-slice-e5b6781b-20261217-fresh-locked-a[1-9][0-9]?'
HOST="\nimport concurrent.futures,json,os,pathlib,re,signal,subprocess,time\nROOT='/dev/shm/combine-slice-e5b6781b-node'+str(NODE)\ndef owned():\n rows=[]\n for p in pathlib.Path('/proc').glob('[0-9]*'):\n  try:\n   env=(p/'environ').read_bytes().split(b'\\0')\n   tag=next((v.split(b'=',1)[1].decode(errors='replace') for v in env if v.startswith(b'MEGAMOE_TEST_RUN_ID=')),None)\n   if not tag or not re.fullmatch(PATTERN,tag) or ('MEGAMOE_TEST_ROOT='+ROOT).encode() not in env:continue\n   fields=(p/'stat').read_text().rsplit(')',1)[1].split();rows.append((int(p.name),fields[19]))\n  except (OSError,ValueError,IndexError):pass\n return rows\nbefore=owned()\nfor sig in [signal.SIGTERM,signal.SIGKILL,signal.SIGKILL]:\n for pid,start in owned():\n  if (pid,start) in owned():\n   try:os.kill(pid,sig)\n   except ProcessLookupError:pass\n time.sleep(1)\nafter=owned()\nprint(json.dumps({'node':NODE,'stopped_tagged_processes':len(before),'owned_remaining':len(after),'data_preserved':True,'npu_queries_run':False}))\n"
JUMP="\nimport concurrent.futures,json,os,pathlib,re,signal,subprocess,time\n\ndef controllers():\n rows=[]\n for p in pathlib.Path('/proc').glob('[0-9]*'):\n  try:\n   env=(p/'environ').read_bytes().split(b'\\0')\n   tag=next((v.split(b'=',1)[1].decode(errors='replace') for v in env if v.startswith(b'MEGAMOE_CONTROLLER_RUN_ID=')),None)\n   if not tag or not re.fullmatch(PATTERN,tag):continue\n   if int(p.name)==os.getpid():raise AssertionError('CLEANUP_INHERITED_CONTROLLER_TAG')\n   fields=(p/'stat').read_text().rsplit(')',1)[1].split();rows.append((int(p.name),fields[19]))\n  except (OSError,ValueError,IndexError):pass\n return rows\nbefore=controllers()\nfor sig in [signal.SIGTERM,signal.SIGKILL]:\n for pid,start in controllers():\n  if (pid,start) in controllers():\n   try:os.kill(pid,sig)\n   except ProcessLookupError:pass\n time.sleep(1)\ndef one(node):\n code='PATTERN='+repr(PATTERN)+'\\nNODE='+str(node)+'\\n'+HOST\n try:\n  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=35)\n  return json.loads(p.stdout) if p.returncode==0 else {'node':node,'ssh_rc':p.returncode,'owned_remaining':None}\n except Exception as error:return {'node':node,'error_type':type(error).__name__,'owned_remaining':None}\nwith concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))\nprint(json.dumps({'task_family':'combine-slice-e5b6781b-20261217-fresh','jump_controllers_stopped':len(before),'jump_controllers_remaining':len(controllers()),'nodes':nodes,'data_preserved':True,'tests_started':False}))\n"

execution=root/'runs/combine-slice-fresh-run/3/execution/execution.json'
terminal=['EXITED','CANCELLED','TIMED_OUT','NOT_STARTED','START_FAILED'];state={}
for _ in range(10):
 if execution.is_file():state=json.loads(execution.read_text())
 if state.get('status') in terminal:break
 time.sleep(1)
code='PATTERN='+repr(PATTERN)+'\nHOST='+repr(HOST)+'\n'+JUMP;compile(code,'slice-stop-jump','exec')
with tempfile.TemporaryFile() as f:
 f.write(code.encode());f.seek(0);result=json.loads(run_jump({'jump':'7.221.134.132','port':8120},'python3 -',input_file=f,timeout=60))
if execution.is_file():state=json.loads(execution.read_text())
result.update(driver_status=state.get('status'),driver_termination_confirmed=state.get('status') in terminal,resume_authorized=False,user_requested_pause=True,npu_queries_run=False)
result['cleanup_confirmed']=result['jump_controllers_remaining']==0 and len(result['nodes'])==8 and all(n.get('owned_remaining')==0 for n in result['nodes'])
result['paused']=result['cleanup_confirmed'] and result['driver_termination_confirmed']
p=root/'combine-slice-fresh-20261217-full.json'
if p.is_file():
 report=json.loads(p.read_text());result['completed_sessions']=report.get('completed_sessions',[]);result['saved_results']=[{k:r[k] for k in ['group','bs','p50_us','correctness'] if k in r} for r in report.get('results',[])]
(root/'combine-slice-fresh-20261217-lock-switch-stop.json').write_text(json.dumps(result));marker.write_text(json.dumps(result))
encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<12000;print(encoded)
if not result['paused']:raise SystemExit(1)
