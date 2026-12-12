"""Run only independent/idle versus shared/real-receive 22-packet batches at 1us; resume only after the first attempt is proved unlaunched."""
from pathlib import Path
from contextlib import redirect_stdout,redirect_stderr
import hashlib,importlib.util,json,os,socket,subprocess,sys,traceback

config=json.loads(sys.argv[1]);assert config['host']=='root@90.90.93.79'
assert socket.gethostname()=='root-79' and os.geteuid()==0
revision=config['revision'];assert revision=='c43c9b79f56d124bc9d1c9e8e33123f480d22df1'
batch=22;assert config['batch_packets']==batch
root=Path('/root/ubx-ep16-urma-'+revision[:12]);label='bs512-urma-send-combined-1us-2a342af-2'
case=root/label
assert not case.exists(),'benchmark case already attempted; inspect saved effects'
assert (root/'build-status.txt').read_text().strip()=='complete 0'
assert (root/'build-revision').read_text().strip()==revision
# Attempt one stopped before calibration and worker launch; preserve those effects.
assert not (root/'bs512-urma-send-combined-1us-2a342af-1').exists()
for old_check in range(1,4):
    old=Path('/root')/('urma-send-'+revision[:12]+'-before-calibration-b22-combined1-c'+str(old_check)+'.json')
    previous=json.loads(old.read_bytes())
    assert previous['phase']=='failed' and previous['ready'] is False
    assert previous['error']=='AssertionError: resource holders remain or a new workload arrived; test not launched'
source=root/'source/dispatch/urma-send-benchmark';build=root/'urma-benchmark-build'
for name in ('urma_send_worker','urma_send.o'):assert (build/name).is_file()
assert (root/'benchmark-workload.json').is_file()
resource=Path(config['resource_script']);assert resource.is_file()
# Public reference fixture and the pinned exporter determine all peer/token ordinals before launch.
route=Path('/root/ubx-ep16-urma-2a342af79972/fixtures/ep16/bs512/expert_ids.bin')
assert hashlib.sha256(route.read_bytes()).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
ordered=root/('benchmark-ordered-schedule-combined-1us-2.json');assert not ordered.exists()
exported=subprocess.run([sys.executable,str(source/'export_schedule.py'),'--routes',str(route),'--output',str(ordered)],capture_output=True,timeout=30)
assert exported.returncode==0,'ordered workload export failed'
known=json.loads(ordered.read_text());expected_counts=json.loads((root/'benchmark-workload.json').read_text())
actual_counts=[[[sum(p==0 for p,t in j),sum(p==1 for p,t in j)] for j in r] for r in known['requests']]
assert actual_counts==expected_counts
order_sha=hashlib.sha256(json.dumps(known['requests'],separators=(',',':')).encode()).hexdigest()
assert order_sha=='6c6ab076a344c260b7edced7afe75b28d44c72c10df22a68900c52b638ba13f7'

cleanup_python=sys.executable
checks={}
def cleanup(boundary):
    signals=0;first_before=None
    for check in range(1,4):
        request='urma-send-'+revision[:12]+'-'+boundary+'-b'+str(batch)+'-combined2-c'+str(check)
        result=subprocess.run([cleanup_python,'-I',str(resource),request],capture_output=True,timeout=160)
        tag=label+'-'+boundary+'-c'+str(check)
        (root/(tag+'-cleanup.stdout.json')).write_bytes(result.stdout)
        (root/(tag+'-cleanup.stderr.log')).write_bytes(result.stderr)
        try:row=json.loads(result.stdout)
        except ValueError:raise RuntimeError('cleanup produced no valid receipt; test not launched')
        signals+=len(row.get('signals',[]))
        if first_before is None:first_before=row.get('before')
        if result.returncode==0:
            assert row['ready'] and row['phase']=='complete'
            checks[boundary]=dict(ready=True,signals=signals,before=first_before,after=row['after'],passes=check)
            return
        assert row.get('error')=='AssertionError: resource holders remain or a new workload arrived; test not launched', 'cleanup failed for a different reason; inspect saved log'
    raise RuntimeError('new resource holders appeared during three bounded cleanup passes; test not launched')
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
    '--sge-bytes','3712','32','64','--schedule',str(root/('benchmark-ordered-schedule-combined-1us-2.json')),'--combined-experiment','--poll-period-ns','1000','--poll-batch-packets',str(batch),'--warmup','10','--measured','50']
error=None
with (root/(label+'-controller.log')).open('x') as log,redirect_stdout(log),redirect_stderr(log):
    sys.argv=argv
    try:runner.main()
    except Exception as exc:error=type(exc).__name__+': '+str(exc);traceback.print_exc()
row=dict(host=config['host'],revision=revision,evidence=str(case),test_passed=False,
    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),resource_prechecks={key:dict(ready=value['ready'],signals=value['signals'],
        cleanup_passes=value['passes'],before_process_count=value['before']['process_count'],after_process_count=value['after']['process_count'],
        before_nic_owner_entries=value['before']['resource_owner_entries'],after_nic_owner_entries=value['after']['resource_owner_entries'])
        for key,value in checks.items()},
    batch_packets=batch,bs512_workload=True,bytes_per_wqe=3808,sg_lengths=[3712,32,64],warmup=10,measured=50,
    retry=True,attempt=2,error=error,identity_checked_cleanup=True)
receipt=case/'receipt.json'
if receipt.is_file():row['receipt']=json.loads(receipt.read_text())
summary=case/'summary.json'
if error is None and summary.is_file():
    report=json.loads(summary.read_text());assert report['test_passed']
    counts=json.loads((root/'benchmark-workload.json').read_text())
    expected=[sum(sum(pair) for pair in rank)*3808 for rank in counts]
    assert report['config']['source_tokens']==512 and report['config']['request_order_sha256']==order_sha
    assert report['config']['independent_sources'] is None and report['config']['variant_independent_sources']==dict(A=True,B=False)
    assert report['config']['combined_experiment'] is True and report['config']['polling_experiment'] is False
    assert report['config']['padding_experiment'] is False and report['config']['reorder_experiment'] is False
    assert report['variant_order']=='alternating AB/BA' and report['rounds_per_rank']==120
    assert set(report['variants'])==set('AB')
    assert report['polling_coverage_verified'] is True and report['poll_records_verified']==61440
    assert len({value['order_sha256'] for value in report['config']['order_metrics'].values()})==1
    variants={}
    for name,value in report['variants'].items():
        assert value['test_passed'] and len(value['ranks'])==16 and len(value['jettys'])==384
        assert value['warmup']==10 and value['measured']==50
        assert value['independent_sources'] is (name=='A')
        assert [r['bytes_per_round'] for r in value['ranks']]==expected
        assert value['all_ranks']['bytes_per_round']==182540288
        polling=value['polling']
        assert polling['mode']==dict(A='idle',B='receive')[name]
        assert polling['workers']==32 and polling['nominal_period_us']==1 and polling['batch_packets']==batch and polling['window_us']==200 and polling['coverage_verified']
        if name=='A':assert polling['read_GB_per_s_per_rank_window']['max']==0
        else:
            assert polling['read_GB_per_s_per_rank_window']['min']>0
            assert polling['full_scan_during_sends_verified'] is True
        variants[name]=dict(independent_sources=value['independent_sources'],rank_mean_GB_per_s=value['rank_mean_GB_per_s'],
            all_ranks_duration_us=value['all_ranks']['duration_us'],polling=polling,
            aligned_start_skew_us=value['aligned_start_skew_us'],
            ranks=[dict(rank=r['rank'],mean_us=r['duration_us']['mean'],
                        GB_per_s=r['GB_per_s']['mean']) for r in value['ranks']])
    assert set(report['paired_rank_median_bandwidth_ratio'])=={'B/A'}
    row.update(test_passed=True,clock_aligned=True,verified_rounds_per_rank=[120]*16,
        variants=variants,variant_order=report['variant_order'],
        paired_rank_median_bandwidth_ratio=report['paired_rank_median_bandwidth_ratio'],
        rank_median_bandwidth_by_order=report['rank_median_bandwidth_by_order'],
        original_order_preserved=True,polling_coverage_verified=True,poll_records_verified=report['poll_records_verified'],
        polling_configuration=report['config']['polling'],
        ordered_requests_verified=True,request_order_sha256=order_sha,source_tokens=512,
        variant_independent_sources=dict(A=True,B=False),source_reuse='A: disjoint per-WQE SGEs; B: shared rank/token hidden+weights and core/token metadata; original order in both',
        summary_sha256=hashlib.sha256(summary.read_bytes()).hexdigest())
else:
    errors=[]
    for rank in range(16):
        path=case/('rank'+str(rank)+'.log')
        if path.is_file():
            lines=path.read_text(errors='replace').splitlines()
            if lines:errors.append(dict(rank=rank,tail=[line[:260] for line in lines[-3:]]))
    row['worker_errors']=errors[:6]
    row['stop_after_failure']=True
def compact(value):
    if isinstance(value,float):return round(value,6)
    if isinstance(value,list):return [compact(item) for item in value]
    if isinstance(value,dict):return {key:compact(item) for key,item in value.items()}
    return value
output=json.dumps(compact(row),separators=(',',':'));assert len(output.encode())<11000
print(output)
if not row['test_passed']:raise SystemExit(10)
