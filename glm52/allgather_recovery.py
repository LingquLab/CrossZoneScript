REMOTE="import json,os,re\nfrom pathlib import Path\nwork=Path('/root/.cache/benchmark-opt-f0e03742/768m7k16p-1');run=work/run_id\nassert re.fullmatch(r'ag-quick-[A-Za-z0-9-]+',run_id)\nresult={'read_only':True,'operation_repeated':False,'kernel_launch':False,'run_id':run_id,'run_exists':run.is_dir(),'ranks':[],'remaining_task_processes':[]}\nstate={}\np=run/'result.json'\nif p.is_file():\n state=json.loads(p.read_text());result['saved_status']=state.get('status');result['saved_error_class']=state.get('error_class');result['cleanup_remaining']=state.get('remaining_task_processes')\nfor rank in range(node*8,node*8+8):\n saved=next((r for r in state.get('ranks',[]) if r['rank']==rank),{})\n row={key:saved.get(key) for key in ('rank','native_exit','correctness_validated','execution_result_valid','validation_error_class')};row['rank']=rank\n for suffix in ('stdout','stderr'):\n  p=run/('rank-'+str(rank)+'.'+suffix)\n  if p.is_file():\n   lines=p.read_text(errors='replace').splitlines();row[suffix+'_bytes']=p.stat().st_size\n   row[suffix+'_errors']=[line[:300] for line in lines if re.search(r'error|fail|mismatch|not support|not found|invalid|timeout|undefined',line,re.I)][-2:]\n   if suffix=='stdout':row['validation_pass_rows']=sum('ROUND_VALIDATION' in line and 'passed=1' in line for line in lines)\n   if rank in (0,8):row[suffix+'_tail']=[line[:450] for line in lines[-3:]]\n result['ranks'].append(row)\nmarker=('BENCHMARK_OWNED_RUN='+str(run)).encode()\nfor p in Path('/proc').glob('[0-9]*'):\n try:\n  if marker in (p/'environ').read_bytes().split(bytes([0])):\n   fields=(p/'stat').read_text().rsplit(')',1)[1].split()\n   if fields[0]!='Z':result['remaining_task_processes'].append({'pid':int(p.name),'exe':(p/'exe').resolve().name,'start_ticks':fields[19]})\n except (OSError,ValueError):pass\nprint(json.dumps(result))\n"
import concurrent.futures,contextlib,hashlib,json,logging,runpy,tempfile,warnings
from pathlib import Path
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
result={'read_only':True,'operation_repeated':False,'kernel_launch':False}
proof=STATE/'allgather-host-allocation-preflight.json'
if proof.is_file():
 saved=json.loads(proof.read_text());result['host_allocation_preflight']=saved
active=STATE/'allgather-goal-active.json'
if active.is_file():
 info=json.loads(active.read_text(encoding='utf-8'));folder=Path(info['campaign']);goal=json.loads((folder/'goal.json').read_text(encoding='utf-8'))
 result['goal']={key:goal.get(key) for key in ('status','build','correctness','error_class','error_message','inflight','next_check_unix')}
 receipts=sorted(folder.glob('attempt-*/receipt.json'),key=lambda path:path.stat().st_mtime)
 if receipts:
  attempt=receipts[-1].parent;receipt=json.loads(receipts[-1].read_text(encoding='utf-8'));run_id=receipt['parameters']['run_id'];local=Path(receipt['result_directory'])
  result['saved_receipt']={key:receipt.get(key) for key in ('status','parameters','result_directory','stage','stage_seconds','error_class','error_message','prepare','readiness','readiness_errors','audit','run','log_collection_error_class')}
  if result['saved_receipt'].get('run'):
   result['saved_receipt']['run']=[{'host':row.get('host'),'exit':row.get('exit'),'status':row.get('result',{}).get('status'),'kernel_launch_requested':row.get('result',{}).get('kernel_launch_requested'),'remaining_task_processes':row.get('result',{}).get('remaining_task_processes')} for row in result['saved_receipt']['run']]
  result['local_diagnostics']={}
  for name in ('0-prepare.stderr','1-prepare.stderr','0-run.stderr','1-run.stderr'):
   p=local/name
   if p.is_file():result['local_diagnostics'][name]=[line[:450] for line in p.read_text(errors='replace').splitlines()[-8:]]
  with (STATE/'allgather-recovery-1.stderr').open('w',encoding='utf-8') as err,contextlib.redirect_stderr(err):
   warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
   access=STATE/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd';helpers=runpy.run_path(str(access))
   def inspect(item):
    node,host=item;return helpers['execute'](host,'node='+repr(node)+chr(10)+'run_id='+repr(run_id)+chr(10)+REMOTE,'allgather-recovery-1',40)
   with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:result['hosts']=list(pool.map(inspect,enumerate(helpers['TARGETS'])))
 else:
  result['attempt_receipts_present']=False
  if goal.get('inflight'):
   attempt=Path(goal['inflight']['attempt'])
   for name in ('stderr','stdout'):
    p=attempt/name
    if p.is_file():result['attempt_'+name+'_tail']=[line[:400] for line in p.read_text(errors='replace').splitlines()[-5:]]
else:result['active_allgather_campaign_present']=False
(STATE/'allgather-recovery-1.json').write_text(json.dumps(result))
output=json.dumps(result);assert len(output.encode())<28000;print(output)
