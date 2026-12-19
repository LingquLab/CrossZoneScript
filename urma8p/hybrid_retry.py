# Copyright (c) 2026 TileXR Project.
# 检查上次测试残留与八卡占用，空闲时使用默认等待复测；保留运行期间可见进程采样。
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
trial=int(args.get('trial',1))
assert trial in (1,2)
folder=Path.cwd()/('hybrid-retry-'+revision[:12]+'-r'+str(trial))
folder.mkdir()

def run(label,child):
    request=folder/(label+'-request.json')
    request.write_text(json.dumps(dict(revision=revision,**child)),encoding='utf-8')
    try:
        result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                              capture_output=True,text=True,timeout=230)
    except subprocess.TimeoutExpired:
        print(json.dumps(dict(task='urma8p',revision=revision,stage='retry_transport',case=label,status='UNKNOWN',reason='bridge_timeout')),flush=True)
        return None
    (folder/(label+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(label+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    records=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if isinstance(value,dict) and value.get('task')=='urma8p': records.append(value)
    if not records:
        print(json.dumps(dict(task='urma8p',revision=revision,stage='retry_transport',case=label,status='UNKNOWN',exit_code=result.returncode,saved_folder=str(folder))),flush=True)
        return None
    return records[-1]

state=run('prior-state',dict(action='inspect_interrupted_case',peer_bytes=134217728,run_tag='diag-control-1g',timeout=45))
if state is None: raise SystemExit(0)
leftovers=[row for row in state['processes'] if row['exists']]
print(json.dumps(dict(task='urma8p',revision=revision,stage='retry_prior_state',remaining_processes=leftovers,
                     controller_pids=state['controller_pids'],idle_device_count=state['idle_device_count'])),flush=True)
if leftovers or state['controller_pids']: raise SystemExit(0)
for tag,weights in [('retry-default-7-6-2',[7,6,2]),('retry-default-100-86-30',[100,86,30])]:
    if trial!=1: tag+='-r'+str(trial)
    available=run(tag+'-before',dict(action='inspect_device_availability',timeout=45))
    if available is None: break
    print(json.dumps(available),flush=True)
    if available.get('idle_device_count')!=8 or available.get('processes'):
        print(json.dumps(dict(task='urma8p',revision=revision,stage='retry_gate',case=tag,status='BUSY_OR_UNKNOWN',test_started=False)),flush=True)
        break
    report=run(tag,dict(action='run_smoke',peer_bytes=134217728,timeout=180,operator_mode='hybrid',weights=weights,
           checks=8,warmup=10,iterations=30,batches=1,run_seconds=120,require_device_status=True,
           chunk_kib=2048,payload_batch=4,wait_iterations=100000000,watch_occupancy=True,run_tag=tag))
    if report is None: break
    perf=[record for row in report.get('ranks',[]) for record in row['records'] if 'mean_us' in record]
    print(json.dumps(dict(task='urma8p',revision=revision,stage='hybrid_retry',case=tag,status=report.get('status'),
        weights=weights,wait_iterations=100000000,peer_bytes=134217728,rank_bytes=1073741824,
        validated_ranks=sum(r['validated'] for r in report.get('ranks',[])),
        correctness_pass_ranks=sum(any(v.get('correctness')=='PASS' for v in r['records']) for r in report.get('ranks',[])),
        errors=report.get('errors',[]),occupancy_samples=report.get('occupancy_samples',[]),
        mean_us_median=statistics.median(r['mean_us'] for r in perf) if perf else None,
        remote_payload_GBps_median=statistics.median(r['remote_payload_GBps'] for r in perf) if perf else None,
        report=report.get('report'))),flush=True)
    after=run(tag+'-after',dict(action='inspect_device_availability',timeout=45))
    if after is not None: print(json.dumps(after),flush=True)
    if report.get('status')!='PASS' or after is None or after.get('idle_device_count')!=8: break
