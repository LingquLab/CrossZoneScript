"""Verify saved evidence and write one portable summary; no SSH or NPU work."""
import csv,hashlib,html,json,math,tempfile,time
from pathlib import Path
from urllib.parse import quote
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
DESKTOP=Path('C:/Users/l00654177/Desktop/拓扑信息')
info=json.loads((STATE/'alltoall-goal-active.json').read_text(encoding='utf-8'));campaign=Path(info['campaign'])
stage1=json.loads((campaign/'goal.json').read_text(encoding='utf-8'))
hccl=json.loads((campaign/'stage2-hccl-result.json').read_text(encoding='utf-8'))
stage3=json.loads((campaign/'stage3-allgather-result.json').read_text(encoding='utf-8'))
assert stage1['status']=='STAGE1_COMPLETE' and stage1['stop_reason']=='TWO_CONSECUTIVE_VALID_TESTS_BELOW_350_GBPS'
assert len(stage1['trials'])==2 and all(row['bandwidth_per_rank_GBps']<350 for row in stage1['trials'])
assert hccl['status']=='PASS' and hccl['ranks']==16 and hccl['input_bytes_per_rank']==805224448 and hccl['nonself_bytes_per_rank']==754897920
assert math.isclose(hccl['effective_per_rank_GBps'],754897920/(hccl['average_device_us']*1000),rel_tol=1e-10)
assert stage3['status']=='STAGE3_COMPLETE' and len(stage3['trials'])==2
assert stage3['correctness']['status']=='PASS' and stage3['correctness']['validated_ranks']==16 and stage3['correctness']['build']=='allgather-build-3'
rows=[];verified=[]
def check_file(path,sha=None):
 p=Path(path);assert p.is_file() and p.stat().st_size>0
 digest=hashlib.sha256(p.read_bytes()).hexdigest()
 if sha:assert digest==sha
 verified.append({'path':str(p),'bytes':p.stat().st_size,'sha256':digest})
 return p
for index,trial in enumerate(stage1['trials'],1):
 visual=trial['visualization'];check_file(visual['entry'],visual['visualization_sha256']);check_file(visual['bandwidth_csv']);check_file(visual['result_json'])
 rows.append({'stage':1,'operator':'Multi-Jetty AllToAll','trial':index,'ranks':16,'input_bytes_per_rank':805224448,'output_bytes_per_rank':'','nonself_bytes_per_rank':754897920,'latency_ms_per_round':trial['internal_ms_per_round'],'effective_per_rank_GBps':trial['bandwidth_per_rank_GBps'],'rounds_per_launch':20,'launches':1,'validation':'PASS','stop_or_target':'two consecutive below 350 GB/s; stop rule satisfied','timing_scope':'native device communication counters','visualization':visual['entry'],'performance_csv':visual['bandwidth_csv']})
check_file(Path(hccl['result_directory'])/'performance.csv');check_file(Path(hccl['result_directory'])/'result.json')
rows.append({'stage':2,'operator':'HCCL AICPU AllToAll','trial':1,'ranks':16,'input_bytes_per_rank':805224448,'output_bytes_per_rank':805224448,'nonself_bytes_per_rank':754897920,'latency_ms_per_round':hccl['average_device_us']/1000,'effective_per_rank_GBps':hccl['effective_per_rank_GBps'],'rounds_per_launch':'','launches':'','validation':'PASS','stop_or_target':'HCCL reference measured; 20 collective invocations','timing_scope':hccl['timing_scope'],'visualization':'','performance_csv':str(Path(hccl['result_directory'])/'performance.csv')})
for trial in stage3['trials']:
 assert trial['geometry']==[7168,7021,8] and trial['effective_per_rank_GBps']>=hccl['effective_per_rank_GBps']
 artifacts=trial['artifacts'];check_file(artifacts['visualization'],artifacts['visualization_sha256']);check_file(artifacts['performance_csv']);check_file(artifacts['jetty_csv'])
 metric=json.loads(check_file(artifacts['performance_json']).read_text(encoding='utf-8'))
 receipt=json.loads(check_file(Path(trial['result_directory'])/'result.json').read_text(encoding='utf-8'))
 assert metric['input_bytes_per_rank']==50326528 and metric['output_bytes_per_rank']==805224448 and metric['nonself_bytes_per_rank']==754897920 and metric['meets_target']
 assert receipt['status']=='PASS' and receipt['validated_ranks']==16 and receipt['validation_rounds_per_rank']==20
 assert receipt['parameters']['build']=='allgather-build-3' and receipt['parameters']['rounds']==20 and receipt['parameters']['launches']==1 and receipt['parameters']['warmup']==0
 assert all(row['exit']==0 and not row['result']['remaining_task_processes'] for row in receipt['audit'])
 ranks=[rank for host in receipt['run'] for rank in host['result']['ranks']]
 assert sorted(row['rank'] for row in ranks)==list(range(16)) and all(row['native_exit']==0 and row['correctness_validated'] and row['validation_rounds']==20 for row in ranks)
 assert math.isclose(trial['effective_per_rank_GBps'],754897920/(trial['internal_ms_per_round']*1e6),rel_tol=1e-10)
 rows.append({'stage':3,'operator':'Multi-Jetty AllGather','trial':trial['index'],'ranks':16,'input_bytes_per_rank':50326528,'output_bytes_per_rank':805224448,'nonself_bytes_per_rank':754897920,'latency_ms_per_round':trial['internal_ms_per_round'],'effective_per_rank_GBps':trial['effective_per_rank_GBps'],'rounds_per_launch':20,'launches':1,'validation':'PASS','stop_or_target':'at least HCCL reference bandwidth','timing_scope':metric['timing_scope'],'visualization':artifacts['visualization'],'performance_csv':artifacts['performance_csv']})
summary={'status':'ALL_THREE_STAGES_COMPLETE','campaign':str(campaign),'completed_unix':time.time(),'per_rank_nonself_bytes_per_round':754897920,'allgather_input_bytes_per_rank':50326528,'allgather_output_bytes_per_rank':805224448,'allgather_source_project':'/root/.cache/benchmark-opt-f0e03742/768m7k16p-1/allgather-source-3/UB_MicroBenchmark-v2-arbitrary-grain-20260916','allgather_build':'/root/.cache/benchmark-opt-f0e03742/768m7k16p-1/allgather-build-3','rows':rows,'verified_artifacts':verified,'timing_note':'Multi-Jetty uses native device counters. AllGather includes pre-transfer synchronization and real self copy but excludes test-data preparation/validation and Host enqueue. HCCL uses an ACL Event interval across 20 calls and may include Host submission gaps; these are different timing scopes.'}
stem='alltoall_allgather_20261203_summary'
if any((DESKTOP/(stem+suffix)).exists() for suffix in ('.json','.csv','.html')):stem+='_'+str(int(time.time()))
json_path=DESKTOP/(stem+'.json');csv_path=DESKTOP/(stem+'.csv');html_path=DESKTOP/(stem+'.html')
summary['summary_files']={'csv':str(csv_path),'json':str(json_path),'html':str(html_path)}
json_path.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
with csv_path.open('x',newline='',encoding='utf-8-sig') as stream:
 writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
def link(path,label):
 if not path:return ''
 relative=Path(path).relative_to(DESKTOP).as_posix();return '<a href="'+quote(relative,safe='/')+'">'+html.escape(label)+'</a>'
body='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>AllToAll / AllGather 性能汇总</title><style>body{font:16px system-ui;max-width:1250px;margin:32px;color:#17212c}table{border-collapse:collapse;width:100%}th,td{padding:12px;border-bottom:1px solid #ddd;text-align:left}p{line-height:1.7}small{color:#536170}</style><h1>AllToAll / AllGather 性能汇总</h1><p>三项任务已完成。AllToAll 连续两次低于 350 GB/s，按约定停止；AllGather 两次均达到 HCCL 基线。</p><p>16 ranks，0 warmup。Multi-Jetty 每次为单 kernel launch、20 rounds；HCCL 为 20 次 collective 调用，耗时取平均。Multi-Jetty 为 7 KiB WQE、4+8 Clos Jetty、7 Fullmesh Jetty、每 Clos Jetty 2 个目的地、轮转粒度 8 WQEs。</p><table><tr><th>阶段 / 测试</th><th>次数</th><th>ms/轮</th><th>GB/s/rank</th><th>校验</th><th>文件</th></tr>'''
for row in rows:
 body+='<tr><td>'+html.escape(str(row['stage'])+' / '+row['operator'])+'</td><td>'+str(row['trial'])+'</td><td>'+f"{row['latency_ms_per_round']:.6f}"+'</td><td>'+f"{row['effective_per_rank_GBps']:.6f}"+'</td><td>PASS</td><td>'+link(row['performance_csv'],'CSV')+' '+link(row['visualization'],'可视化')+'</td></tr>'
body+='</table><p>AllToAll / HCCL 输入 767.921875 MiB/rank。AllGather 输入 47.9951171875 MiB/rank，输出 767.921875 MiB/rank；均按每 rank 非自身数据量 754,897,920 bytes 计算有效带宽。</p><p>Multi-Jetty 使用设备计数器。AllGather 包含传输前同步与自身拷贝，不包含测试数据准备、校验和 Host 下发。HCCL 使用 20 次调用的 ACL Event 区间，可能包含 Host 下发间隙；两者计时范围不同。</p><p>'+link(csv_path,'汇总 CSV')+' '+link(json_path,'汇总 JSON')+'</p></html>'
html_path.write_text(body,encoding='utf-8')
summary['summary_files']={'csv':str(csv_path),'json':str(json_path),'html':str(html_path)}
(campaign/'all-three-stages-complete.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
(STATE/'allgather-finalization-result.json').write_text(json.dumps(summary,ensure_ascii=False),encoding='utf-8')
result={'status':summary['status'],'summary_files':summary['summary_files'],'verified_artifact_count':len(verified),'allgather_effective_per_rank_GBps':[row['effective_per_rank_GBps'] for row in rows if row['stage']==3],'allgather_internal_ms_per_round':[row['latency_ms_per_round'] for row in rows if row['stage']==3],'hccl_effective_per_rank_GBps':hccl['effective_per_rank_GBps'],'validated_ranks':16,'validated_full_rounds_per_trial':20,'cleanup_verified':True,'kernel_launch':False,'summary_html_sha256':hashlib.sha256(html_path.read_bytes()).hexdigest()}
print(json.dumps(result,ensure_ascii=False))
