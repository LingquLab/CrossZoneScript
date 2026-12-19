# Copyright (c) 2026 TileXR Project.
# 串行扩大混合负载，并以相同每 rank 1GiB 工作负载标定三类路径的有效容量。
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['revision']=='a1d60e792018f76bba6054d2f7b715a8820ef1c9'
folder=Path.cwd()/('hybrid-ladder-'+args['revision'][:12])
folder.mkdir()
stages=[('mixed-1m','hybrid',1048576,[7,6,2]),
        ('mixed-8m','hybrid',8388608,[7,6,2]),
        ('control-8m','control',8388608,[7,6,2]),
        ('mixed-32m','hybrid',33554432,[7,6,2]),
        ('mixed-128m','hybrid',134217728,[7,6,2]),
        ('pure-128m','fullmesh',134217728,[7,6,2]),
        ('clos6-128m','hybrid',134217728,[0,1,0]),
        ('clos2-128m','hybrid',134217728,[0,0,1])]
for tag,mode,size,weights in stages:
    large=size>=33554432
    iterations=30 if large else 3
    batches=3 if large else 1
    child=dict(action='run_smoke',revision=args['revision'],peer_bytes=size,timeout=390,
               operator_mode=mode,weights=weights,checks=8,warmup=10 if large else 2,iterations=iterations,batches=batches,
               run_seconds=300,require_device_status=True,chunk_kib=2048,payload_batch=8,run_tag=tag)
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
    assert result.returncode==0 and len(reports)==1,'Ladder stage failed: '+tag+'; saved per-stage evidence retained'
    report=reports[0]
    assert report['status']=='PASS' and len(report['ranks'])==8
    assert all(row['exit_code']==0 and row['validated'] for row in report['ranks'])
    perf=[record for row in report['ranks'] for record in row['records'] if 'mean_us' in record]
    assert len(perf)==8*batches and all(row['device_status']=='PASS' and row['check']=='PASS' for row in perf)
    print(json.dumps(dict(task='urma8p',revision=args['revision'],stage='hybrid_ladder',case=tag,status='PASS',
          operator_mode=mode,weights=weights,peer_bytes=size,rank_bytes=size*8,validated_ranks=8,correctness_rounds=8,device_status='PASS',
          iterations=iterations,batches=batches,
          mean_us_min=min(row['mean_us'] for row in perf),mean_us_median=statistics.median(row['mean_us'] for row in perf),
          mean_us_max=max(row['mean_us'] for row in perf),
          remote_payload_GBps_min=min(row['remote_payload_GBps'] for row in perf),
          remote_payload_GBps_median=statistics.median(row['remote_payload_GBps'] for row in perf),
          remote_payload_GBps_max=max(row['remote_payload_GBps'] for row in perf),report=report['report'])),flush=True)
