# Copyright (c) 2026 TileXR Project.
# 比较通知粒度与容量分流比例，再对最佳配置做独立持续传输和三类端口采样。
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
revision='a1d60e792018f76bba6054d2f7b715a8820ef1c9'
assert args['revision']==revision
folder=Path.cwd()/('hybrid-tuning-'+revision[:12]); folder.mkdir()

def report_from(text):
    rows=[]
    for line in text.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if value.get('stage')=='candidate_smoke': rows.append(value)
    assert len(rows)==1
    r=rows[0]
    assert r['status']=='PASS' and r.get('operator_mode')=='hybrid' and len(r['ranks'])==8
    assert all(rank['exit_code']==0 and rank['validated'] for rank in r['ranks'])
    return r

def summarize(tag,r,chunk,batch,weights,iterations=30,batches=3):
    assert r.get('weights')==weights
    perf=[v for rank in r['ranks'] for v in rank['records'] if 'mean_us' in v]
    assert len(perf)==8*batches and all(v['device_status']=='PASS' and v['check']=='PASS' for v in perf)
    slowest=[max(v['mean_us'] for v in perf if v['batch']==b) for b in range(batches)]
    score=statistics.median(slowest)
    row=dict(task='urma8p',revision=revision,stage='hybrid_tuning',case=tag,status='PASS',
          chunk_kib=chunk,payload_batch=batch,weights=weights,rank_bytes=1073741824,
          validated_ranks=8,correctness_rounds=8,device_status='PASS',iterations=iterations,batches=batches,
          mean_us_median=statistics.median(v['mean_us'] for v in perf),slowest_rank_batch_median_us=score,
          remote_payload_GBps_median=statistics.median(v['remote_payload_GBps'] for v in perf),
          remote_payload_GBps_min=min(v['remote_payload_GBps'] for v in perf),
          remote_payload_GBps_max=max(v['remote_payload_GBps'] for v in perf),report=r['report'])
    print(json.dumps(row),flush=True)
    return row

def run(tag,chunk,batch,weights,wire=False):
    child=dict(action='run_wire_sample' if wire else 'run_smoke',revision=revision,
               peer_bytes=134217728,operator_mode='hybrid',weights=weights,checks=8,warmup=10,
               iterations=4000 if wire else 30,batches=1 if wire else 3,run_seconds=300,
               require_device_status=True,chunk_kib=chunk,payload_batch=batch,run_tag=tag,timeout=390)
    request=folder/(tag+'-request.json'); request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                          capture_output=True,text=True,timeout=430)
    (folder/(tag+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(tag+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    assert result.returncode==0,'Tuning stage failed: '+tag+'; saved per-stage evidence retained'
    return report_from(result.stdout)

baseline=Path.cwd()/('hybrid-ladder-'+revision[:12])/'mixed-128m-stdout.log'
best=summarize('retained-2m-b8',report_from(baseline.read_text(encoding='utf-8')),2048,8,[7,6,2])
for chunk,batch in [(512,4),(512,8),(1024,4),(1024,8),(2048,2),(2048,4)]:
    tag='hy-tune-c'+str(chunk)+'-b'+str(batch)
    row=summarize(tag,run(tag,chunk,batch,[7,6,2]),chunk,batch,[7,6,2])
    if row['slowest_rank_batch_median_us']<best['slowest_rank_batch_median_us']: best=row
# 三条单路径实测约 300:258:91，用共同尺度保持所有权重在接口范围内。
row=summarize('hy-capacity-weights',run('hy-capacity-weights',best['chunk_kib'],best['payload_batch'],[100,86,30]),
              best['chunk_kib'],best['payload_batch'],[100,86,30])
if row['slowest_rank_batch_median_us']<best['slowest_rank_batch_median_us']: best=row
(folder/'selection.json').write_text(json.dumps(best,indent=2),encoding='utf-8')
r=run('hy-wire-selected',best['chunk_kib'],best['payload_batch'],best['weights'],wire=True)
assert r.get('sampled') and r.get('wire_valid') and len(r['wire_rows'])==30
summary=summarize('hy-wire-selected',r,best['chunk_kib'],best['payload_batch'],best['weights'],4000,1)
roles=[]
for device in (0,4):
    for role,count in [('fullmesh',7),('clos6',6),('clos2',2)]:
        ports=[p for p in r['wire_rows'] if p['device']==device and p['role']==role]
        assert len(ports)==count and all(p['active_window'] and p['query_exit']==0 for p in ports)
        roles.append(dict(device=device,role=role,ports=count,
          TX_sum_MB_per_sec=sum(p['values']['TX'] for p in ports),RX_sum_MB_per_sec=sum(p['values']['RX'] for p in ports),
          TX_min_MB_per_sec=min(p['values']['TX'] for p in ports),TX_max_MB_per_sec=max(p['values']['TX'] for p in ports)))
print(json.dumps(dict(task='urma8p',revision=revision,stage='hybrid_three_path_sampling',status='PASS',
      selected_case=best['case'],weights=best['weights'],chunk_kib=best['chunk_kib'],payload_batch=best['payload_batch'],
      role_summaries=roles,wire_rows=r['wire_rows'],sampled_performance=summary,report=r['report'])),flush=True)
