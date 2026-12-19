# Copyright (c) 2026 TileXR Project.
# 串行扩大同一候选的每 peer 负载；任一阶段失败立即停止并保留各阶段输出。
import argparse
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['revision']=='c199850de8d8d717d8454dffc1cdb2fd21722578'
assert args['peer_sizes']==[65540,1048576,8388608]
folder=Path.cwd()/('ladder-'+args['revision'][:12])
folder.mkdir()
for size in args['peer_sizes']:
    child=dict(action='run_smoke',revision=args['revision'],peer_bytes=size,timeout=150)
    request=folder/(str(size)+'-request.json')
    request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                          capture_output=True,text=True,timeout=190)
    (folder/(str(size)+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(str(size)+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    reports=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if value.get('stage')=='candidate_smoke': reports.append(value)
    assert result.returncode==0 and len(reports)==1,'Stage failed; saved per-size evidence retained'
    report=reports[0]
    assert report['status']=='PASS' and len(report['ranks'])==8
    assert all(row['exit_code']==0 and row['validated'] for row in report['ranks'])
    perf=[record for row in report['ranks'] for record in row['records'] if 'mean_us' in record]
    assert len(perf)==8 and all(row['check']=='PASS' for row in perf)
    print(json.dumps(dict(task='urma8p',revision=args['revision'],stage='smoke_ladder',status='PASS',
          peer_bytes=size,rank_bytes=size*8,validated_ranks=8,correctness_rounds=8,
          mean_us_min=min(row['mean_us'] for row in perf),mean_us_max=max(row['mean_us'] for row in perf),
          remote_payload_GBps_min=min(row['remote_payload_GBps'] for row in perf),
          remote_payload_GBps_max=max(row['remote_payload_GBps'] for row in perf),
          timing='acl_event_span',report=report['report'])),flush=True)
