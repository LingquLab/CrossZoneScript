"""读取最近的 PR271 资格验证状态；不启动或重跑任何通信任务。"""
import contextlib,hashlib,json,logging,runpy,tempfile,time,warnings
from pathlib import Path
state=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
iteration=int(globals().get('qualification_iteration',3));assert 1<=iteration<=10
pointer=state/('pr271-qualification-'+str(iteration)+'.json');assert pointer.is_file()
saved=json.loads(pointer.read_text())
result={'read_only':True,'kernel_launch':False,'operation_repeated':False,'qualification':{k:saved.get(k) for k in ('status','phase','error_class','error_message','result_directory')},'installation':saved.get('install',[]),'jobs':[],'profiles':[],'hosts':[]}
for row in saved.get('jobs',[]):
 job=row.get('result',{});native=job.get('native',{})
 result['jobs'].append({'host':row.get('host'),'remote_exit':row.get('exit'),'job':{k:job.get(k) for k in ('job_id','status','exit','error_class','error','stdout_json_valid','termination_unconfirmed')},'native':{k:native.get(k) for k in ('status','run_directory','implementation','bytes','mode','kernel_launch_requested','mpi_exit','blocked_before_go','error_class','error','cleanup','cleanup_error','global_topology_unchanged','native_row')}})
for item in saved.get('profile_summaries',[]):
 result['profiles'].append({'label':item.get('label'),'hosts':[{'host':r.get('host'),'exit':r.get('exit'),'status':r.get('result',{}).get('status')} for r in item.get('hosts',[])]})
remote="import hashlib,json,re,statistics\nfrom decimal import Decimal\nfrom pathlib import Path\napp=Path('/root/.cache/tilexr-pr271-f0e03742/build-1/runtime-1');proof=json.loads((app.parent/'build-result.json').read_text());node=proof['node']\nfailed=app/'results/pr271-20261204T100927-8cdbc95a'\nhccl=app/'results/pr271-20261204T100854-fac3327b'\nout={'read_only':True,'kernel_launch':False,'node':node,'faults':[],'hccl_kernel_statistics':[],'baseline_candidates':[]}\nfor rank in (node*8,node*8+5):\n selected=[]\n for path in sorted((failed/('plog-rank-'+str(rank))).glob('**/*')):\n  if not path.is_file() or path.stat().st_size>12000000 or path.suffix not in ('.log','.txt'):continue\n  for line in path.read_text(errors='replace').splitlines():\n   if re.search(r'errcode|error.code|mte.*error|aix.*error|comm_flag|error.*addr|exception.*addr|aicore.*error|fault.*addr|ErrorInfo|aic_error|aiv_error',line,re.I) and len(selected)<8:\n    selected.append({'file':path.name,'text':line[-800:]})\n out['faults'].append({'rank':rank,'selected':selected})\nsource=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test/opbase_test/hccl_alltoall_rootinfo_test.cc');text=source.read_text();out['hccl_source_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()\nout['hccl_control_statements']=[{'line':i,'text':line.strip()} for i,line in enumerate(text.splitlines(),1) if 125<=i<=180 and re.search(r'for \\(int|HcclAlltoAll\\(|if \\(check',line)][:8]\nfor rank in range(node*8,node*8+8):\n sample=json.loads((hccl/('kernel-samples-rank-'+str(rank)+'.json')).read_text());rows=sample['samples'];assert len(rows)==41\n def start(row):\n  fields=row['start'];key=next(k for k in fields if re.search(r'task.?start',k,re.I));return Decimal(fields[key])\n ordered=sorted(rows,key=start);assert len({start(r) for r in ordered})==41\n measured=ordered[20:40];values=[v['duration_us'] for v in measured]\n out['hccl_kernel_statistics'].append({'rank':rank,'total_aiv_samples':41,'selected_measured_samples':20,'kernel_mean_us':statistics.mean(values),'kernel_min_us':min(values),'kernel_max_us':max(values),'selection':'chronological AivKernel indices 20 through 39; source contract separately verified'})\nbase=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test/bin/all_reduce_test');out['aiv_only_baseline_binary']={'path':str(base),'exists':base.is_file(),'sha256':hashlib.sha256(base.read_bytes()).hexdigest() if base.is_file() else None}\ncount=0\nfor directory in (Path('/root/hccl_alltoall'),Path('/root/.cache/benchmark-opt-f0e03742/768m7k16p-1'),app.parent):\n for path in directory.glob('**/*.json'):\n  if path.stat().st_size>256000 or not re.search(r'result|receipt|qualification|status',path.name,re.I):continue\n  count+=1\n  if count>2000:break\n  raw=path.read_text(errors='replace')\n  if 'aiv_only' in raw:\n   try:value=json.loads(raw)\n   except json.JSONDecodeError:continue\n   out['baseline_candidates'].append({'path':str(path),'status':value.get('status') if isinstance(value,dict) else None,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})\n if count>2000:break\nout['baseline_records_scanned']=count\nprint(json.dumps(out))\n"
local=Path(saved['result_directory'])
result['controller_diagnostics']=[]
for path in sorted(local.glob('export-*.stderr'))+sorted(local.glob('install-runtime-*.stderr')):
 result['controller_diagnostics'].append({'file':path.name,'tail':[line[:400] for line in path.read_text(errors='replace').splitlines()[-6:]]})
with (state/('pr271-qualification-recovery-'+str(iteration)+'-access.stderr')).open('w',encoding='utf-8') as diagnostic,contextlib.redirect_stderr(diagnostic):
 warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
 access=state/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd';helpers=runpy.run_path(str(access))
 for host in helpers['TARGETS']:
  try:
   for attempt in range(3):
    try:row=helpers['execute'](host,remote,'pr271-fault-details-1',150);break
    except helpers['paramiko'].AuthenticationException:
     if attempt==2:raise
     time.sleep(10)
   result['hosts'].append(row)
  except Exception as error:result['hosts'].append({'host':host,'error_class':type(error).__name__})
(state/('pr271-fault-details-1.json')).write_text(json.dumps(result,indent=2))
output=json.dumps(result);assert len(output.encode())<30000;print(output)
