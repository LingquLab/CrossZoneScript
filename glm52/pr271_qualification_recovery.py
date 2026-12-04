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
remote=r'''import csv,collections,json,re,runpy
from pathlib import Path
app=Path('/root/.cache/tilexr-pr271-f0e03742/build-1/runtime-1');node=json.loads((app.parent/'build-result.json').read_text())['node']
out={'read_only':True,'kernel_launch':False,'node':node,'jobs':[],'runs':[],'diagnostics':[]}
def tail(path,count=8):
 if not path.is_file():return []
 return [line[:450] for line in path.read_text(errors='replace').splitlines()[-count:]]
for path in sorted((app/'controller-jobs').glob('*/result.json'))[-4:]:
 value=json.loads(path.read_text());out['jobs'].append({k:value.get(k) for k in ('job_id','status','pid','start_ticks','exit','error_class','error','termination_unconfirmed')})
 if value.get('status')!='PASS':out['diagnostics'].append({'path':str(path.parent/'stderr'),'tail':tail(path.parent/'stderr')})
for run in sorted((app/'results').glob('pr271-*'))[-4:]:
 value=json.loads((run/'result.json').read_text()) if (run/'result.json').exists() else {}
 record={k:value.get(k) for k in ('status','run_id','run_directory','implementation','bytes','mode','kernel_launch_requested','mpi_exit','error_class','error','cleanup','native_row')};record['local_path']=str(run)
 record['mpi_stderr_tail']=tail(run/'mpi.stderr');record['rank_diagnostics']=[]
 for rank in range(node*8,node*8+8):
  outpath=run/('rank-'+str(rank)+'.stdout');errpath=run/('rank-'+str(rank)+'.stderr')
  text=outpath.read_text(errors='replace') if outpath.is_file() else '';err=errpath.read_text(errors='replace') if errpath.is_file() else ''
  selected=[line[:450] for line in (text+'\n'+err).splitlines() if re.search(r'error|fail|invalid|Traceback|Exception',line,re.I)][:3]
  if selected or rank==node*8:record['rank_diagnostics'].append({'rank':rank,'selected_errors':selected,'stdout_tail':tail(outpath,5) if rank==node*8 else [],'stderr_tail':tail(errpath,5) if rank==node*8 else []})
 record['export_logs']=[{'file':p.name,'tail':tail(p)} for p in sorted(run.glob('export-rank-*.log')) if str(node*8) in p.stem][:2]
 record['profile_paths']=[str(p.relative_to(run)) for p in sorted((run/'profiles').glob('rank-*'))]
 record['csv_diagnostics']=[]
 for path in sorted((run/'profiles'/('rank-'+str(node*8))).glob('**/op_summary*.csv'))[:3]:
  with path.open(newline='',encoding='utf-8-sig') as stream:
   reader=csv.DictReader(stream);headers=list(reader.fieldnames or []);rows=list(reader)
  keys=[k for k in headers if re.search(r'(kernel|op).*(name|type)|task.?type',k,re.I)]
  groups=collections.Counter(' | '.join(row.get(k,'') for k in keys) for row in rows)
  record['csv_diagnostics'].append({'path':str(path),'headers':headers,'rows':len(rows),'identities':groups.most_common(10)})
 errors=[]
 for path in sorted((run/('plog-rank-'+str(node*8))).glob('**/plog-*.log')):
  if path.stat().st_size>20000000:continue
  for line in path.read_text(errors='replace').splitlines():
   if '[ERROR]' in line and len(errors)<4:errors.append(line[-450:])
 record['hccl_errors']=errors
 out['runs'].append(record)
module=runpy.run_path(str(app/'run.py'),run_name='read_only_diagnostic')
out['occupancy']=module['inventory']()
for record in out['runs']:record['remaining_owned_processes']=module['owned'](Path(record['local_path']))
print(json.dumps(out))
'''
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
    try:row=helpers['execute'](host,remote,'pr271-qualification-readonly-recovery-2',150);break
    except helpers['paramiko'].AuthenticationException:
     if attempt==2:raise
     time.sleep(10)
   result['hosts'].append(row)
  except Exception as error:result['hosts'].append({'host':host,'error_class':type(error).__name__})
(state/('pr271-qualification-recovery-'+str(iteration)+'.json')).write_text(json.dumps(result,indent=2))
output=json.dumps(result);assert len(output.encode())<30000;print(output)
