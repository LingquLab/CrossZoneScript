import ast,hashlib

def derive_hccl_sweep(original):
 s=original.decode('utf-8');tree=ast.parse(s)
 export=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='EXPORT_SOURCE')
 export=export.replace('import concurrent.futures,csv,hashlib,json,math,re,statistics,subprocess,time','import concurrent.futures,csv,hashlib,json,math,re,statistics,subprocess,time\nfrom decimal import Decimal')
 old=" else:assert len(matched)>=40,'AIV kernel path not confirmed for all warmup/measured calls'"
 new=""" else:
  assert len(matched)==41,'Expected 20 warmup,20 measured and one check AivKernel; preserve profile for offline diagnosis'
  def start(row):
   key=next(k for k in row['start'] if re.search(r'task.?start',k,re.I));return Decimal(row['start'][key])
  ordered=sorted(matched,key=start);assert len({start(row) for row in ordered})==41
  values=[row['duration_us'] for row in ordered[20:40]]
  data.update(selected_measured_samples=20,kernel_mean_us=statistics.mean(values),kernel_min_us=min(values),kernel_max_us=max(values),selection='AivKernel chronological [20,40); warmup and check excluded')"""
 assert old in export;export=export.replace(old,new)
 export=export.replace("text=source.read_text()", "assert hashlib.sha256(source.read_bytes()).hexdigest()=='f56dc63d0edb8ee979f3f23acdd2e02416662347a52e9897e9d6e9a9a5503957'\n text=source.read_text()")
 compile(export,'HCCL official measured kernel export','exec')
 lines=s.splitlines()
 for n in tree.body:
  if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='EXPORT_SOURCE':lines[n.lineno-1]='EXPORT_SOURCE='+repr(export)
 s='\n'.join(lines)+'\n'
 s=s.replace("POINTER=STATE/'pr271-qualification-3.json'", "POINTER=STATE/'pr271-hccl-aiv-sweep-1.json'").replace('qualification-controller-result-3.json','hccl-aiv-sweep-controller-result.json').replace('qualification-access-3.stderr','hccl-aiv-sweep-access.stderr')
 a=s.index('deployment=json.loads(');b=s.index('local=Path(',a)
 s=s[:a]+"""prior=json.loads((STATE/'pr271-qualification-3.json').read_text());assert prior['phase']=='tilexr-original-32768-correctness' and prior['status']=='FAIL_NEEDS_SAVED_RECOVERY'
reused=next(row for row in prior['jobs'] if row.get('result',{}).get('native',{}).get('implementation')=='hccl' and row.get('result',{}).get('native',{}).get('status')=='PASS')
assert reused['result']['native']['bytes']==1024 and reused['result']['native']['profile_hccl']
baseline=json.loads((STATE/'pr271-aiv-only-baseline-1.json').read_text());assert baseline['status']=='FAIL_NEEDS_SAVED_RECOVERY'
assert baseline['phase']=='hccl-aiv-only-32768-once' and len(baseline['jobs'])==1
proof=json.loads((STATE/'pr271-build-3.json').read_text());assert proof['status']=='PASS'
"""+s[b:]
 s=s.replace("'phase':'DEPLOY_RUNTIME'", "'phase':'VERIFY_EXISTING_RUNTIME'").replace("'jobs':[],'profile_summaries':[],'install':[]", "'jobs':[reused],'profile_summaries':[],'install':[],'measurements':[],'pr_status':'BLOCKED_BY_FAILED_AIV_ONLY_ENVIRONMENT_BASELINE'")
 a=s.index('  source_sha=');b=s.index('  def wait_idle(',a)
 verification="""  for node in range(2):
   code="import hashlib,json\\nfrom pathlib import Path\\np=Path("+repr(APP+'/run.py')+")\\nassert hashlib.sha256(p.read_bytes()).hexdigest()=='eb2e5969e740b3827b4b7c9e5f51deddb140257f1fe0cce5cb3bc3d7489478a1'\\nprint(json.dumps({'status':'VERIFIED','kernel_launch':False}))\\n"
   row=execute(node,code,'verify-existing-runtime',60);receipt['install'].append(row);save();assert row['exit']==0 and row['result']['status']=='VERIFIED'
"""
 s=s[:a]+verification+s[b:]
 a=s.index("  hccl=run_job(");b=s.index('  save()\nexcept BaseException',a)
 work="""  for size in [1024<<index for index in range(8)]:
   for trial in (1,2):
    label='hccl-aiv-sweep-'+str(size)+'-trial-'+str(trial)
    native=reused['result']['native'] if size==1024 and trial==1 else run_job(label,'hccl',size,'profile',True)
    item={'bytes':size,'trial':trial,'reused_saved_measurement':size==1024 and trial==1,'native':native};receipt['measurements'].append(item);save()
    hosts=export(native,label);ranks=[rank for host in hosts for rank in host['result']['ranks']]
    assert sorted(rank['rank'] for rank in ranks)==list(range(16)) and all(rank['selected_measured_samples']==20 for rank in ranks)
    item.update(kernel_max_rank_mean_us=max(rank['kernel_mean_us'] for rank in ranks),kernel_rank_means_us=[rank['kernel_mean_us'] for rank in sorted(ranks,key=lambda row:row['rank'])],correctness='success',profile_measured_samples=320)
    save()
  receipt.update(status='HCCL_SWEEP_COMPLETE_PR_BLOCKED_BY_BASELINE',phase='COMPLETE_HCCL_ONLY',tilexr_operator_tests_repeated=False,completed_hccl_trials=16)
"""
 s=s[:a]+work+s[b:]
 s=s[:s.index("summary={'status':receipt['status']")]
 report="""import csv,html,statistics
rows=[]
for size in [1024<<index for index in range(8)]:
 samples=[item for item in receipt['measurements'] if item['bytes']==size];assert len(samples)==2
 kernel=statistics.mean(item['kernel_max_rank_mean_us'] for item in samples)
 rows.append({'input_KiB_per_rank':size//1024,'peer_bytes':size//16,'pr271_kernel_us':None,'pr271_status':'CORRECTNESS_FAILED_507035' if size==32768 else 'NOT_RUN_ENVIRONMENT_BASELINE_FAILED','hccl_aiv_kernel_us':kernel,'hccl_native_event_us':statistics.mean(item['native']['native_device_average_us'] for item in samples),'hccl_native_GBps':statistics.mean(item['native']['native_GBps'] for item in samples),'hccl_kernel_effective_GBps':size*15/16/(kernel*1000),'hccl_correctness':'success','trials':2})
report={'status':receipt['status'],'rows':rows,'parameters':{'ranks':16,'warmup':20,'measured_calls':20,'trials':2,'accelerator':'aiv','topology':'ub-clos','buffer_mib':1024,'timing':'official AivKernel Task Duration(us); each trial takes maximum rank mean over 20 measured kernels, then mean across two trials'},'pr271_failure':prior['jobs'][-1]['result']['native'],'aiv_only_baseline_failure':baseline['jobs'][0]['result']['native'],'measurements':receipt['measurements'],'system_topology_unchanged':True,'cleanup_verified':True}
paths={kind:local/('hccl_aiv_1k_to128k.'+kind) for kind in ('json','csv','html')}
paths['json'].write_text(json.dumps(report,indent=2),encoding='utf-8')
with paths['csv'].open('w',newline='',encoding='utf-8-sig') as stream:
 writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
columns=list(rows[0]);table='<table><thead><tr>'+''.join('<th>'+html.escape(column)+'</th>' for column in columns)+'</tr></thead><tbody>'
for row in rows:table+='<tr>'+''.join('<td>'+html.escape('未测' if row[column] is None else str(round(row[column],5)) if isinstance(row[column],float) else str(row[column]))+'</td>' for column in columns)+'</tr>'
table+='</tbody></table>'
paths['html'].write_text('<!doctype html><meta charset="utf-8"><title>PR271 与 HCCL AIV 小数据测试</title><style>body{font:15px system-ui;margin:32px}table{border-collapse:collapse}th,td{padding:9px;border:1px solid #ccc}th{background:#eee}</style><h1>PR271 与 HCCL AIV 小数据测试</h1><p>16 ranks；每档 warmup 20 次、正式 20 次，共两轮。HCCL kernel 耗时采用官方 profiler 的 AivKernel，排除 warmup 和结果校验。</p><p>PR 原始 32 KiB 正确性失败：507035 / AIX_LINK_ERROR。相同设备和 UB CLOS 拓扑的官方 AIV-only 路径资格检查也发生 507034 设备超时，PR 侧测试已停止，未计算性能比。</p>'+table,encoding='utf-8')
receipt['summary_files']={kind:str(path) for kind,path in paths.items()};save()
summary={'status':receipt['status'],'pr_status':receipt['pr_status'],'rows':rows,'validated_hccl_trials':len(receipt['measurements']),'new_hccl_trials':15,'reused_hccl_trials':1,'pr_tests_repeated':False,'cleanup_verified':True,'summary_files':receipt['summary_files']}
output=json.dumps(summary);assert len(output.encode())<24000;print(output)
"""
 s+=report
 s=s.replace('部署私有启动器，验证 HCCL AIV 与 PR 原始形状，并检查官方 kernel 采集完整性。','保留 PR 侧环境失败，复用首档结果并完成官方 HCCL AIV 小数据 kernel 测试。')
 compile(s,'pr271_hccl_aiv_sweep.py','exec')
 return s.encode('utf-8')

import runpy,tempfile
from pathlib import Path
state=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
original=(state/'pr271-qualify-resume3-b88718c4d502.py').read_bytes()
assert hashlib.sha256(original).hexdigest()=='76c50d09fe464c0a43d978176982f01443e0486b7187219cbcbe9094745c5372'
source=derive_hccl_sweep(original)
assert hashlib.sha256(source).hexdigest()=='65a538b49d1d813c2dc5f767d8d17e16084c9becc24557f7985c3c006b910ce7'
path=state/'pr271-hccl-aiv-sweep-controller-1.py';path.write_bytes(source)
runpy.run_path(str(path),run_name='__main__')
