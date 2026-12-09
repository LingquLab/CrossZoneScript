"""Compare the private EP16 rank-bias fix with the original RoCE branch."""
import json
import subprocess

from transport import find_ssh

REMOTE = r'''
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
old = pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')
d = root / 'fixed-compare-v4'
assert not d.exists(), 'Inspect the prior fixed comparison before retrying'
d.mkdir()
receipt = d / 'receipt.json'
state = {'status': 'RUNNING', 'diagnostic_only': True, 'local_fix': 'EP16 RDMA target peer rank x 1024-byte bias',
         'candidate_revision': cfg['candidate_revision'], 'baseline_revision': cfg['baseline_revision'],
         'capacity': 512, 'cases': []}

def save():
    receipt.write_text(json.dumps(state, indent=2))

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
    perf = result['dispatch']
    ranks = perf['ranks']
    assert len(ranks) == 16 and all(len(rank['kernel_us']) == 100 for rank in ranks)
    slow = [max(rank['kernel_us'][i] for rank in ranks) for i in range(50, 100)]
    row.update(status='PASS', correctness='passed', clock_acceptance=acceptance,
               performance={key: perf[key] for key in
                            ('mean_kernel_us', 'p50_kernel_us', 'p99_kernel_us',
                             'min_rank_mean_kernel_us', 'max_rank_mean_kernel_us')},
               slowest_rank_mean_us=statistics.mean(slow), summary_file=str(report_file))

prior_receipt = root / 'fixed-compare-v3' / 'receipt.json'
prior = json.loads(prior_receipt.read_text())
assert prior['status'] == 'INCOMPLETE_OR_FAILED' and prior.get('stopped_for_occupancy')
assert prior['baseline_revision'] == cfg['baseline_revision']
assert prior['candidate_revision'] == cfg['candidate_revision']
assert len(prior['cases']) == 1
reused = dict(prior['cases'][0])
assert (reused['variant'], reused['batch'], reused['status']) == ('baseline', 128, 'PASS')
assert reused['exit_code'] == 0 and pathlib.Path(reused['summary_file']).is_file()
reused['reused_from_receipt'] = str(prior_receipt)
state['cases'].append(reused)
state['planned_new_cases'] = 5
changed = []
save()
try:
    assert hashlib.sha256(pathlib.Path(cfg['test_script']).read_bytes()).hexdigest() == cfg['test_script_sha256']
    assert occupancy(180), 'Timed out waiting for 16 idle NPUs'
    fixed_runtime = d / 'candidate-runtime'
    shutil.copytree(pathlib.Path(cfg['candidate_python']).parent.parent, fixed_runtime, symlinks=True)
    header = fixed_runtime / 'lib/python3.11/site-packages/deep_ep/include/deep_ep/impls/ep/dispatch_ep16.hpp'
    source = header.read_text()
    assert 'EP16_RDMA_RAW' not in source and 'EP16_ID_DIAG' not in source
    before = '        const uint64_t target = mem.recv + uint64_t(descriptor >> 4U) * L::kLocalSlotBytes;'
    after = ('        const uint64_t target = uint64_t(peer) * 1024U + mem.recv +\n'
             '                                uint64_t(descriptor >> 4U) * L::kLocalSlotBytes;')
    assert source.count(before) == 1
    header.write_text(source.replace(before, after))
    state['fixed_header_sha256'] = hashlib.sha256(header.read_bytes()).hexdigest()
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
    for variant, batch in (('candidate', 128), ('baseline', 256), ('candidate', 256), ('baseline', 512), ('candidate', 512)):
        if not occupancy(120):
            state['stopped_for_occupancy'] = True
            break
        name = f'{variant}-bs{batch}-m512-fixed-v4'
        case_dir = d / name
        case_dir.mkdir()
        row = {'variant': variant, 'batch': batch, 'status': 'RUNNING',
               'source_dirty': variant == 'candidate', 'started': time.time()}
        state['cases'].append(row)
        save()
        args = list(command['argv'])
        args[0] = str(fixed_runtime / 'bin/python') if variant == 'candidate' else cfg['baseline_python']
        args[2] = cfg['test_script']
        for key, value in {'--num-tokens': str(batch), '--num-max-tokens-per-rank': '512',
                           '--output-dir': str(case_dir / 'output'), '--run-name': name,
                           '--clock-align-lead-us': '10000000',
                           '--clock-align-interval-us': '1000'}.items():
            args[args.index(key) + 1] = value
        exports = dict(command['exports'])
        exports.update(DEEPEP_UBX_RDMA_GID_INDEX='1',
                       DEEPEP_LL_RUN_REVISION=cfg[variant + '_revision'],
                       DEEPEP_LL_RUN_DIRTY='1' if variant == 'candidate' else '0',
                       EP_JIT_CACHE_DIR=str(root / 'baseline-jit-cache') if variant == 'baseline' else str(d / 'candidate-jit-cache'),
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
                rc = p.wait(timeout=600)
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
        if 'Graph replay profiler saw' in row.get('error', ''):
            state['stopped_for_profiler'] = True
            break
        if not row['posttest_idle']:
            state['stopped_for_occupancy'] = True
            break
    state['status'] = 'PASS' if len(state['cases']) == 6 and all(row['status'] == 'PASS' for row in state['cases']) and not state.get('stopped_for_occupancy') else 'INCOMPLETE_OR_FAILED'
except Exception as exc:
    state.update(status='SETUP_OR_EXECUTION_ERROR', error=str(exc)[:500])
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
                                        'cases', 'neighbor_cleanup', 'error') if key in state}
for row in brief['cases']:
    row.pop('pid', None)
print(json.dumps(brief, separators=(',', ':')))
'''

p = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=REMOTE,
                   capture_output=True, text=True, timeout=5600)
if p.returncode:
    raise RuntimeError('Fixed comparison setup failed: ' + p.stderr[-500:])
print(p.stdout.strip())
