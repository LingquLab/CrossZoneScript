import concurrent.futures,contextlib,hashlib,json,logging,runpy,tempfile,warnings
from pathlib import Path
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
active=json.loads((STATE/'hccl-alltoall-active.json').read_text(encoding='utf-8'));run_id=active['run_id'];local=Path(active['result_directory'])
saved=json.loads((local/'result.json').read_text(encoding='utf-8'))
REMOTE="import json,os,re\nfrom pathlib import Path\nwork=Path('/root/.cache/benchmark-opt-f0e03742/768m7k16p-1');run=work/run_id\nresult={'read_only':True,'kernel_launch':False,'run_id':run_id,'existing_files':[],'ranks':[],'remaining_task_processes':[]}\nfor name in ('launch-result.json','launch.json'):\n p=run/name\n if p.is_file():result[name]=json.loads(p.read_text())\nfor name in ('mpi.stderr','mpi.stdout'):\n p=run/name\n if p.is_file():\n  lines=p.read_text(errors='replace').splitlines();result[name]=[line[:450] for line in lines[-10:]]\nfor rank in range(node*8,node*8+8):\n record={'rank':rank,'started':(run/('rank-'+str(rank)+'.started.json')).is_file(),'busy_file':(run/('rank-'+str(rank)+'.busy.json')).is_file()}\n for suffix in ('stdout','stderr'):\n  p=run/('rank-'+str(rank)+'.'+suffix)\n  if p.is_file():\n   lines=p.read_text(errors='replace').splitlines();record[suffix+'_bytes']=p.stat().st_size\n   errors=[line[:400] for line in lines if re.search(r'error|fail|not support|not found|Traceback|invalid|No such',line,re.I)]\n   record[suffix+'_errors']=errors[-3:]\n   if rank in (0,8):record[suffix+'_tail']=[line[:450] for line in lines[-8:]]\n result['ranks'].append(record)\nmarker=('BENCHMARK_HCCL_RUN='+str(run)).encode()\nfor p in Path('/proc').glob('[0-9]*'):\n try:\n  if marker in (p/'environ').read_bytes().split(bytes([0])):\n   fields=(p/'stat').read_text().rsplit(')',1)[1].split()\n   if fields[0]!='Z':result['remaining_task_processes'].append({'pid':int(p.name),'exe':(p/'exe').resolve().name,'start_ticks':fields[19]})\n except (OSError,ValueError):pass\nprint(json.dumps(result))\n"
with (STATE/'hccl-stage2-recovery-1.stderr').open('w',encoding='utf-8') as err,contextlib.redirect_stderr(err):
 warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
 access=STATE/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd'
 helpers=runpy.run_path(str(access))
 def inspect(item):
  node,host=item;return helpers['execute'](host,'node='+repr(node)+chr(10)+'run_id='+repr(run_id)+chr(10)+REMOTE,'hccl-stage2-recovery-1',45)
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:hosts=list(pool.map(inspect,enumerate(helpers['TARGETS'])))
result={'read_only':True,'kernel_launch':False,'saved_result':{key:saved.get(key) for key in ('status','error_class','error_message','result_directory','configuration','launch','cleanup','audit','test_wall_seconds')},'hosts':hosts}
(STATE/'hccl-stage2-recovery-1.json').write_text(json.dumps(result))
text=json.dumps(result);assert len(text.encode())<26000;print(text)
