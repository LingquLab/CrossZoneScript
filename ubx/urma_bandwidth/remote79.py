"""Run one standalone send-only benchmark on server79 after authorized NPU/NIC boundary cleanup."""
from pathlib import Path
from contextlib import redirect_stdout,redirect_stderr
import hashlib,importlib.util,json,os,socket,subprocess,sys,traceback

config=json.loads(sys.argv[1]);assert config['host']=='root@90.90.93.79'
assert socket.gethostname()=='root-79' and os.geteuid()==0
revision=config['revision'];assert revision=='6c6bb5ed4b93dce5ce3338bb964bf0ec391c2306'
root=Path('/root/ubx-ep16-urma-'+revision[:12]);label='bs512-urma-send-replay-2a342af-1'
case=root/label
assert not case.exists(),'benchmark case already attempted; inspect saved effects'
assert (root/'build-status.txt').read_text().strip()=='complete 0'
assert (root/'build-revision').read_text().strip()==revision
source=root/'source/dispatch/urma-send-benchmark';build=root/'urma-benchmark-build'
for name in ('urma_send_worker','urma_send.o'):assert (build/name).is_file()
assert (root/'benchmark-workload.json').is_file()
resource=Path(config['resource_script']);assert resource.is_file()
checks={}
def cleanup(boundary):
    result=subprocess.run([sys.executable,'-I',str(resource),'urma-send-'+revision[:12]+'-'+boundary+'-1'],capture_output=True,timeout=160)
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
    '--sge-bytes','3712','32','64','--workload',str(root/'benchmark-workload.json'),'--warmup','10','--measured','50']
error=None
with (root/(label+'-controller.log')).open('x') as log,redirect_stdout(log),redirect_stderr(log):
    sys.argv=argv
    try:runner.main()
    except Exception as exc:error=type(exc).__name__+': '+str(exc);traceback.print_exc()
row=dict(host=config['host'],revision=revision,evidence=str(case),test_passed=False,
    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),resource_prechecks=checks,
    bs512_workload=True,bytes_per_wqe=3808,sg_lengths=[3712,32,64],warmup=10,measured=50,
    retry=False,error=error)
receipt=case/'receipt.json'
if receipt.is_file():row['receipt']=json.loads(receipt.read_text())
summary=case/'summary.json'
if error is None and summary.is_file():
    report=json.loads(summary.read_text());assert report['test_passed']
    counts=json.loads((root/'benchmark-workload.json').read_text())
    expected=[sum(sum(pair) for pair in rank)*3808 for rank in counts]
    assert len(report['ranks'])==16 and len(report['jettys'])==384
    assert [r['bytes_per_round'] for r in report['ranks']]==expected
    row.update(test_passed=True,clock_aligned=True,verified_rounds_per_rank=[60]*16,
        rank_mean_GB_per_s=report['rank_mean_GB_per_s'],all_ranks=report['all_ranks'],
        aligned_start_skew_us=report['aligned_start_skew_us'],
        ranks=[dict(rank=r['rank'],bytes=r['bytes_per_round'],mean_us=r['duration_us']['mean'],
                    p95_us=r['duration_us']['p95'],GB_per_s=r['GB_per_s']['mean']) for r in report['ranks']],
        paths=[dict(rank=r['rank'],path=r['path'],bytes=r['bytes_per_round'],
                    mean_us=r['duration_us']['mean'],GB_per_s=r['GB_per_s']['mean']) for r in report['paths']],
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
