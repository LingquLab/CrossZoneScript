"""Run one standalone send-only benchmark on server79 after authorized NPU/NIC boundary cleanup."""
from pathlib import Path
from contextlib import redirect_stdout,redirect_stderr
import hashlib,importlib.util,json,os,socket,subprocess,sys,traceback

config=json.loads(sys.argv[1]);assert config['host']=='root@90.90.93.79'
assert socket.gethostname()=='root-79' and os.geteuid()==0
revision=config['revision'];assert revision=='f3daad5ec5eaac17fba4f6395852609c62ecce2a'
root=Path('/root/ubx-ep16-urma-'+revision[:12]);label='bs512-urma-send-ordered-reuse-2a342af-2'
case=root/label
assert not case.exists(),'benchmark case already attempted; inspect saved effects'
assert (root/'build-status.txt').read_text().strip()=='complete 0'
assert (root/'build-revision').read_text().strip()==revision
source=root/'source/dispatch/urma-send-benchmark';build=root/'urma-benchmark-build'
for name in ('urma_send_worker','urma_send.o'):assert (build/name).is_file()
assert (root/'benchmark-workload.json').is_file()
resource=Path(config['resource_script']);assert resource.is_file()
# Public reference fixture and the pinned exporter determine all peer/token ordinals before launch.
route=Path('/root/ubx-ep16-urma-2a342af79972/fixtures/ep16/bs512/expert_ids.bin')
assert hashlib.sha256(route.read_bytes()).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
ordered=root/'benchmark-ordered-schedule-2.json';assert not ordered.exists()
exported=subprocess.run([sys.executable,str(source/'export_schedule.py'),'--routes',str(route),'--output',str(ordered)],capture_output=True,timeout=30)
assert exported.returncode==0,'ordered workload export failed'
known=json.loads(ordered.read_text());expected_counts=json.loads((root/'benchmark-workload.json').read_text())
actual_counts=[[[sum(p==0 for p,t in j),sum(p==1 for p,t in j)] for j in r] for r in known['requests']]
assert actual_counts==expected_counts
order_sha=hashlib.sha256(json.dumps(known['requests'],separators=(',',':')).encode()).hexdigest()
assert order_sha=='6c6ab076a344c260b7edced7afe75b28d44c72c10df22a68900c52b638ba13f7'

# The system Python lacks pidfd_open on this host. Select an installed interpreter
# with both pidfd APIs before cleanup; never replace identity-safe signaling by raw PID kill.
cleanup_python=None
for candidate in (sys.executable,'/root/miniconda3/bin/python3'):
    if not Path(candidate).is_file():continue
    probe=subprocess.run([candidate,'-I','-c','import os,signal,sys;sys.exit(0 if hasattr(os,"pidfd_open") and hasattr(signal,"pidfd_send_signal") else 2)'],capture_output=True,timeout=8)
    if probe.returncode==0:cleanup_python=candidate;break
assert cleanup_python,'no installed Python has the required pidfd APIs; no cleanup or benchmark launched'
checks={}
def cleanup(boundary):
    result=subprocess.run([cleanup_python,'-I',str(resource),'urma-send-'+revision[:12]+'-'+boundary+'-2'],capture_output=True,timeout=160)
    (root/(label+'-'+boundary+'-cleanup.stdout.json')).write_bytes(result.stdout)
    (root/(label+'-'+boundary+'-cleanup.stderr.log')).write_bytes(result.stderr)
    assert result.returncode==0,'NPU/NIC cleanup failed before benchmark; inspect saved cleanup log'
    row=json.loads(result.stdout);assert row['ready'] and row['phase']=='complete'
    checks[boundary]=dict(ready=row['ready'],signals=len(row['signals']),before=row['before'],after=row['after'])
cleanup('before-calibration')
sys.path.insert(0,str(source))
spec=importlib.util.spec_from_file_location('urma_send_runner',source/'run.py')
runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
original=runner.calibrate_local

def calibrate(args,nics):
    result=original(args,nics);cleanup('after-calibration');return result
runner.calibrate_local=calibrate
clock=Path('/root/ubx-ep16-urma-2a342af79972/dispatch-build')
assert (clock/'ubx_clock_calibrate').is_file() and (clock/'ubx_clock_wait.o').is_file()
clock_install=Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install')
rootinfo=Path('/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json')
argv=[str(source/'run.py'),'--build',str(build),'--output',str(case),'--rootinfo',str(rootinfo),
    '--clock-build',str(clock),'--clock-install',str(clock_install),'--nics',*['hrn5_'+str(i//2) for i in range(16)],
    '--sge-bytes','3712','32','64','--schedule',str(root/'benchmark-ordered-schedule-2.json'),'--warmup','10','--measured','50']
error=None
with (root/(label+'-controller.log')).open('x') as log,redirect_stdout(log),redirect_stderr(log):
    sys.argv=argv
    try:runner.main()
    except Exception as exc:error=type(exc).__name__+': '+str(exc);traceback.print_exc()
row=dict(host=config['host'],revision=revision,evidence=str(case),test_passed=False,
    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),resource_prechecks=checks,
    bs512_workload=True,bytes_per_wqe=3808,sg_lengths=[3712,32,64],warmup=10,measured=50,
    retry=False,error=error,pidfd_cleanup_supported=True)
receipt=case/'receipt.json'
if receipt.is_file():row['receipt']=json.loads(receipt.read_text())
summary=case/'summary.json'
if error is None and summary.is_file():
    report=json.loads(summary.read_text());assert report['test_passed']
    counts=json.loads((root/'benchmark-workload.json').read_text())
    expected=[sum(sum(pair) for pair in rank)*3808 for rank in counts]
    assert len(report['ranks'])==16 and len(report['jettys'])==384
    assert report['config']['source_tokens']==512 and report['config']['request_order_sha256']==order_sha
    assert [r['bytes_per_round'] for r in report['ranks']]==expected
    row.update(test_passed=True,clock_aligned=True,verified_rounds_per_rank=[60]*16,
        rank_mean_GB_per_s=report['rank_mean_GB_per_s'],all_ranks=report['all_ranks'],
        aligned_start_skew_us=report['aligned_start_skew_us'],
        ranks=[dict(rank=r['rank'],bytes=r['bytes_per_round'],mean_us=r['duration_us']['mean'],
                    p95_us=r['duration_us']['p95'],GB_per_s=r['GB_per_s']['mean']) for r in report['ranks']],
        paths=[dict(rank=r['rank'],path=r['path'],bytes=r['bytes_per_round'],
                    mean_us=r['duration_us']['mean'],GB_per_s=r['GB_per_s']['mean']) for r in report['paths']],
        ordered_requests_verified=True,request_order_sha256=order_sha,source_tokens=512,
        source_reuse='rank/token hidden+weights; core/token metadata',
        summary_sha256=hashlib.sha256(summary.read_bytes()).hexdigest())
else:
    errors=[]
    for rank in range(16):
        path=case/('rank'+str(rank)+'.log')
        if path.is_file():
            lines=path.read_text(errors='replace').splitlines()
            if lines:errors.append(dict(rank=rank,tail=lines[-1][:260]))
    row['worker_errors']=errors[:6]
    row['stop_after_failure']=True
output=json.dumps(row,separators=(',',':'));assert len(output.encode())<11000
print(output)
if not row['test_passed']:raise SystemExit(10)
