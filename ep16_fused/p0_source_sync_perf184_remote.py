
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import time

root = pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
cfg = json.loads((root / 'prepare-receipt.json').read_text())
assert cfg['status'] == 'PREPARED'
exact=json.loads((root/'fp8-exact-ids-v1/prepare-receipt.json').read_text())
cfg['test_script']=exact['corrected_test_script']
cfg['test_script_sha256']=exact['corrected_test_sha256']
assert cfg['test_script_sha256']=='2e52ee10716210e06c5ce8ddb1ace4ebabd50db0c93e3402fb1bf409b9995560'
old = pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')
d = root / 'p0-source-sync-perf-v1'
assert not d.exists(), 'Inspect the prior fixed comparison before retrying'
d.mkdir()
receipt = d / 'receipt.json'
state = {'status': 'RUNNING', 'diagnostic_only': False, 'local_fix': 'P0 source slot synchronization performance baseline',
         'candidate_revision': 'c2743cc8a5250bd905aec1fae7fd242c65f5e5b2', 'baseline_revision': cfg['baseline_revision'],
         'capacity': 512, 'cases': []}

def save():
    temp = receipt.with_suffix('.tmp')
    temp.write_text(json.dumps(state, indent=2))
    temp.replace(receipt)

def occupancy(wait=120):
    p = subprocess.run(['python3', str(old / 'check_npu_status.py'), str(old / 'env_list.json'),
                        '--wait-timeout', str(wait), '--interval', '5'],
                       capture_output=True, text=True, timeout=wait + 30)
    return p.returncode == 0

def clean(text):
    return re.sub(r'[\x00-\x08\x0b-\x1f]', '', text)

def summarize(row, case_dir, name):
    report_file = case_dir / 'output' / name / 'summary.json'
    if row['exit_code'] != 0 or not report_file.is_file():
        row['status'] = 'FAIL'
        stderr = case_dir / 'stderr.log'
        row['error'] = clean(stderr.read_text(errors='replace'))[-900:] if stderr.is_file() else 'No stderr log'
        return
    report = json.loads(report_file.read_text())
    assert report['status'] == 'completed' and report['world_size'] == 16 and report['result_count'] == 1
    result = report['results'][0]
    assert result['correctness'] == 'passed'
    acceptance = result['clock_alignment']['acceptance']
    assert all(acceptance[key] for key in ('records_complete', 'all_cores_waited', 'no_early_release'))
    assert acceptance['count_outputs_checked'] == 100
    perf=result['dispatch']
    assert len(perf['ranks'])==16 and all(len(x['kernel_us'])==100 for x in perf['ranks'])
    row['performance']={k:perf[k] for k in ('mean_kernel_us','p50_kernel_us','p99_kernel_us','min_rank_mean_kernel_us','max_rank_mean_kernel_us')}
    row['slowest_rank_mean_us']=statistics.mean(max(x['kernel_us'][i] for x in perf['ranks']) for i in range(50,100))
    import csv,math
    metrics={}
    for path in (case_dir/'output').rglob('kernel_details.csv'):
        with path.open(encoding='utf-8-sig',newline='') as stream:
            records=[x for x in csv.DictReader(stream) if 'dispatch_jit' in x.get('Name','')][-50:]
        for rec in records:
            for key in ('aiv_time(us)','aiv_scalar_time(us)','aiv_mte2_time(us)','aiv_mte3_time(us)','aiv_vec_time(us)','aiv_icache_miss_rate'):
                try:value=float(rec.get(key,'nan'))
                except ValueError:continue
                if math.isfinite(value):metrics.setdefault(key,[]).append(value)
    assert len(metrics) == 6 and all(len(values)==800 for values in metrics.values()), 'Incomplete PMU tail samples'
    row['profiler_metrics']={key:{'mean':statistics.mean(values),'samples':len(values)} for key,values in metrics.items()}
    row.update(status='PASS', correctness='passed', clock_acceptance=acceptance,
               profiling_enabled=True, summary_file=str(report_file))

changed = []
save()
try:
    assert hashlib.sha256(pathlib.Path(cfg['test_script']).read_bytes()).hexdigest() == cfg['test_script_sha256']
    gate = json.loads((root / 'p0-source-sync512-v1/receipt.json').read_text())
    assert gate['status'] == 'PASS' and gate['published_candidate_revision'] == 'c2743cc8a5250bd905aec1fae7fd242c65f5e5b2'
    state['stage'] = 'occupancy_before_launch'
    save()
    assert occupancy(180), 'Timed out waiting for 16 idle NPUs'
    fixed_runtime = root / 'p0-source-sync512-v1/candidate-runtime'
    cfg['candidate_revision']='c2743cc8a5250bd905aec1fae7fd242c65f5e5b2'
    state['candidate_revision']=cfg['candidate_revision']
    header = fixed_runtime / 'lib/python3.11/site-packages/deep_ep/include/deep_ep/impls/ep/dispatch_ep16.hpp'
    state['fixed_header_sha256'] = hashlib.sha256(header.read_bytes()).hexdigest()
    assert state['fixed_header_sha256'] == 'bf01f3ffecf5451dd91c6592ec295da8be9a8e67ea052e9519e7e28323c018a4', 'Fixed header changed'
    state['profiling_enabled'] = True
    state['test_script_sha256'] = cfg['test_script_sha256']
    save()
    assert pathlib.Path('/sys/class/net/enP1s107f0/address').read_text().strip() == '94:0e:e7:1f:da:e2'
    for iface in ('ens100f0', 'ens101f0', 'ens102f0', 'ens103f0',
                  'enP1s104f0', 'enP1s105f0', 'enP1s106f0'):
        q = subprocess.run(['ip', '-j', 'neigh', 'show', 'to', '30.30.30.124', 'dev', iface],
                           capture_output=True, text=True, check=True)
        prior = json.loads(q.stdout)
        if prior and any(item.get('state') != ['FAILED'] for item in prior):
            assert all(item.get('lladdr') == '94:0e:e7:1f:da:e2' for item in prior)
            continue
        subprocess.run(['ip', 'neigh', 'replace', '30.30.30.124', 'lladdr',
                        '94:0e:e7:1f:da:e2', 'nud', 'permanent', 'dev', iface],
                       capture_output=True, check=True)
        changed.append(iface)
    command = json.loads((old / 'test-command-attempt9.json').read_text())
    for variant, batch in (('candidate',128),('candidate',256),('candidate',512)):
        if not occupancy(120):
            state['stopped_for_occupancy'] = True
            break
        name = f'{variant}-bs{batch}-m512-p0sync-perf-v1'
        case_dir = d / name
        case_dir.mkdir()
        row = {'variant': variant, 'batch': batch, 'status': 'RUNNING',
               'source_dirty': variant == 'candidate', 'started': time.time()}
        state['stage'] = f'{variant}.bs{batch}'
        state['cases'].append(row)
        save()
        args = list(command['argv'])
        args[0] = str(fixed_runtime / 'bin/python') if variant == 'candidate' else cfg['baseline_python']
        args[2] = cfg['test_script']
        for key,value in (('--correctness-repeats','3'),('--clock-align-replays','1')):
            if key in args: args[args.index(key)+1]=value
            else: args.extend([key,value])
        for key, value in {'--num-tokens': str(batch), '--num-max-tokens-per-rank': '512',
                           '--output-dir': str(case_dir / 'output'), '--run-name': name,
                           '--clock-align-lead-us': '10000000',
                           '--clock-align-interval-us': '1000'}.items():
            args[args.index(key) + 1] = value
        exports = dict(command['exports'])
        exports.update(DEEPEP_UBX_RDMA_GID_INDEX='1',
                       DEEPEP_LL_RUN_REVISION=cfg[variant + '_revision'],
                       DEEPEP_LL_RUN_DIRTY='1' if variant == 'candidate' else '0',
                       EP_JIT_CACHE_DIR=str(root / 'baseline-jit-cache') if variant == 'baseline' else str(root / 'p0-source-sync512-v1/candidate-jit-cache'),
                       OUTPUT_DIR=str(case_dir / 'output'), ASCEND_HOME_PATH=cfg['cann'],
                       SHMEM_ROOT=cfg['sdk'], TORCH_DEVICE_BACKEND_AUTOLOAD='0',
                       SHMEM_LOG_PATH=str(case_dir / 'shmem-logs'))
        (case_dir / 'shmem-logs').mkdir()
        (case_dir / 'command.json').write_text(json.dumps({'argv': args, 'exports': exports}, indent=2))
        prefix = ('set -e\nsource ' + shlex.quote(cfg['cann'] + '/set_env.sh') +
                  ' >/dev/null 2>&1\nunset PYTHONPATH RANK WORLD_SIZE LOCAL_RANK DEEPEP_LL_INIT_TRACE\n'
                  'ulimit -Sn 65536\n')
        for key, value in exports.items():
            prefix += 'export ' + key + '=' + shlex.quote(value) + '\n'
        with (case_dir / 'stdout.log').open('w') as out, (case_dir / 'stderr.log').open('w') as err:
            p = subprocess.Popen(['bash', '--noprofile', '--norc', '-c', prefix + shlex.join(args)],
                                 stdout=out, stderr=err, cwd=case_dir, start_new_session=True)
            row['pid'] = p.pid
            save()
            try:
                launch_deadline = time.monotonic() + 420
                row['occupancy_samples'] = 0
                while p.poll() is None:
                    if time.monotonic() >= launch_deadline:
                        raise subprocess.TimeoutExpired(p.args, 420)
                    foreign = foreign_npu_processes(p.pid)
                    row['occupancy_samples'] += 1
                    if p.poll() is not None:
                        break
                    if foreign:
                        row['external_interference'] = foreign
                        state['stopped_for_interference'] = True
                        save()
                        raise subprocess.TimeoutExpired(p.args, 420)
                    save()
                    time.sleep(5)
                rc = p.returncode
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
                try:
                    p.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                rc = 124
        row.update(exit_code=rc, elapsed_seconds=round(time.time() - row['started'], 2))
        try:
            summarize(row, case_dir, name)
        except Exception as exc:
            row.update(status='FAIL', error=str(exc)[:900])
        row['posttest_idle'] = occupancy(120)
        save()
        if row['status'] != 'PASS':
            break
        if state.get('stopped_for_interference'):
            break
        if not row['posttest_idle']:
            state['stopped_for_occupancy'] = True
            break
    state['stage'] = 'finished'
    state['status'] = 'PASS' if len(state['cases']) == 3 and all(row['status'] == 'PASS' for row in state['cases']) and not state.get('stopped_for_occupancy') else 'INCOMPLETE_OR_FAILED'
except Exception as exc:
    state.update(status='SETUP_OR_EXECUTION_ERROR', error=type(exc).__name__ + ': ' + str(exc)[:500])
finally:
    failures = []
    for iface in changed:
        p = subprocess.run(['ip', 'neigh', 'del', '30.30.30.124', 'dev', iface], capture_output=True)
        if p.returncode:
            failures.append(iface)
    state['neighbor_cleanup'] = {'removed': changed, 'failures': failures}
    if failures:
        state['status'] = 'CLEANUP_ERROR'
    save()

brief = {key: state.get(key) for key in ('status', 'diagnostic_only', 'local_fix',
                                        'candidate_revision', 'baseline_revision',
                                        'fixed_header_sha256', 'stopped_for_occupancy', 'stopped_for_profiler',
                                        'cases', 'neighbor_cleanup', 'stopped_for_interference', 'error', 'profiling_enabled', 'previous_v8_status', 'passed_baseline_summary') if key in state}
for row in brief['cases']:
    row.pop('pid', None)
print(json.dumps(brief, separators=(',', ':')))

if state['status'] != 'PASS': raise SystemExit(1)
