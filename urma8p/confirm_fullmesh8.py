# Copyright (c) 2026 TileXR Project.
# 同一候选、同一 1GiB/rank 工作负载串行比较分块参数；完整校验且任一失败停止。
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['revision']=='7a2b99e588f314b83d90383c65aff19c30de2aea'
configs=[(2048,8),(2048,8),(2048,8)]
folder=Path.cwd()/('confirm-'+args['revision'][:12])
folder.mkdir()
for trial,(chunk,batch) in enumerate(configs,1):
    tag='confirm'+str(trial)+'-c'+str(chunk)+'-b'+str(batch)
    child=dict(action='run_smoke',revision=args['revision'],peer_bytes=134217728,timeout=390,
               checks=8,warmup=10,iterations=30,batches=3,run_seconds=300,require_device_status=True,
               chunk_kib=chunk,payload_batch=batch,run_tag=tag)
    request=folder/(tag+'-request.json')
    request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                          capture_output=True,text=True,timeout=430)
    (folder/(tag+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(tag+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    reports=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if value.get('stage')=='candidate_smoke': reports.append(value)
    assert result.returncode==0 and len(reports)==1,'Tuning stage failed; saved tagged evidence retained'
    report=reports[0]
    assert report['status']=='PASS' and len(report['ranks'])==8
    assert all(row['exit_code']==0 and row['validated'] for row in report['ranks'])
    perf=[record for row in report['ranks'] for record in row['records'] if 'mean_us' in record]
    assert len(perf)==24 and all(row['check']=='PASS' and row.get('device_status')=='PASS' for row in perf)
    print(json.dumps(dict(task='urma8p',revision=args['revision'],stage='fullmesh8_confirmation',trial=trial,status='PASS',
          peer_bytes=134217728,rank_bytes=1073741824,chunk_kib=chunk,payload_batch=batch,
          validated_ranks=8,correctness_rounds=8,device_status='PASS',iterations=30,batches=3,
          mean_us_median=statistics.median(row['mean_us'] for row in perf),
          mean_us_min=min(row['mean_us'] for row in perf),mean_us_max=max(row['mean_us'] for row in perf),
          remote_payload_GBps_min=min(row['remote_payload_GBps'] for row in perf),
          remote_payload_GBps_median=statistics.median(row['remote_payload_GBps'] for row in perf),
          remote_payload_GBps_max=max(row['remote_payload_GBps'] for row in perf),
          timing='acl_event_span',report=report['report'])),flush=True)
