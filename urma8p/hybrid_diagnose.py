# Copyright (c) 2026 TileXR Project.
# 串行验证诊断候选，保留失败返回与首错误；短等待的结果不作为性能验收。
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
revision=args['revision']
assert revision=='1c431b79f55e981ad40b00cb91cfa2b31046513a'
folder=Path.cwd()/('hybrid-diagnose-'+revision[:12])
folder.mkdir()
cases=[('diag-small',65540,[100,86,30],3,1,2),
       ('diag-control-1g',134217728,[7,6,2],30,1,10),
       ('diag-capacity-1g',134217728,[100,86,30],30,1,10)]
for tag,size,weights,iterations,batches,warmup in cases:
    child=dict(action='run_smoke',revision=revision,peer_bytes=size,timeout=180,
               operator_mode='hybrid',weights=weights,checks=8,warmup=warmup,
               iterations=iterations,batches=batches,run_seconds=120,require_device_status=True,
               chunk_kib=2048,payload_batch=4,wait_iterations=1000000,run_tag=tag)
    request=folder/(tag+'-request.json')
    request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                          capture_output=True,text=True,timeout=225)
    (folder/(tag+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(tag+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    reports=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if value.get('stage')=='candidate_smoke': reports.append(value)
    if len(reports)!=1:
        print(json.dumps(dict(task='urma8p',revision=revision,stage='hybrid_diagnose',case=tag,
            status='NO_RESULT',exit_code=result.returncode,saved_folder=str(folder))),flush=True)
        break
    report=reports[0]
    perf=[record for row in report['ranks'] for record in row['records'] if 'mean_us' in record]
    print(json.dumps(dict(task='urma8p',revision=revision,stage='hybrid_diagnose',case=tag,status=report['status'],
          diagnostic_only=True,peer_bytes=size,weights=weights,wait_iterations=child['wait_iterations'],
          validated_ranks=sum(row['validated'] for row in report['ranks']),
          ranks=[dict(rank=row['rank'],exit_code=row['exit_code'],validated=row['validated'],
             correctness_pass=any(r.get('correctness')=='PASS' for r in row['records']),
             phases=[r['phase'] for r in row['records'] if 'phase' in r]) for row in report['ranks']],
          errors=report.get('errors',[]),
          mean_us_median=statistics.median(r['mean_us'] for r in perf) if perf else None,
          report=report['report'])),flush=True)
    if result.returncode or report['status']!='PASS': break
