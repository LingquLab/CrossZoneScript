
import hashlib
import json
import os
import pathlib
import re
import shlex
import signal
import subprocess
import time

root = pathlib.Path('/root/deepep-build-validation/ep16-p2-ac81daf-host79-v1')
cfg = json.loads((root/'prepare-receipt.json').read_text())
assert cfg['status']=='PREPARED'
# Use one complete CANN installation for this process. 9.3.0's OPP lacks Range;
# 9.2.T101 carries the matching Ascend950 Range files and reports ops 9.3.0.
cfg['cann'] = '/usr/local/Ascend/cann-9.2.T101'
assert cfg['revision']=='ac81daf2dc25e6e080567f598b1515fd6b9c043f'
cfg['candidate_revision']=cfg['revision']
cfg['baseline_revision']='755a14e5aa9877103588fc92c86f4799d9cd2c00'
d=root/'bs512-v3'
assert not d.exists(),'Inspect prior receipt before retry'
d.mkdir()
receipt = d / 'receipt.json'
state = {'status': 'RUNNING', 'cann': cfg['cann'], 'opp_provenance': 'cann-9.2.T101 opp metadata Version=9.3.0 with Ascend950 Range files', 'diagnostic_only': False, 'local_fix': 'Stage selected payloads and submit RDMA before source MEM',
         'candidate_revision': 'ac81daf2dc25e6e080567f598b1515fd6b9c043f', 'baseline_revision': cfg['baseline_revision'],
         'capacity': 512, 'cases': []}

def save():
    temp = receipt.with_suffix('.tmp')
    temp.write_text(json.dumps(state, indent=2))
    temp.replace(receipt)

def query(i):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=12)
    pids=[int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
    if p.returncode or (not pids and 'No process in device' not in p.stdout):
        return {'device':i,'query_error':p.returncode or 1}
    return {'device':i,'pids':pids}

def occupancy(wait=120):
    deadline=time.monotonic()+wait
    while True:
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:rows=list(pool.map(query,range(16)))
        if all(not x.get('query_error') and not x['pids'] for x in rows):return True
        if time.monotonic()>=deadline:return False
        time.sleep(5)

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
    assert acceptance['replays_verified'] == 3
    assert result.get('dispatch') is None, 'Unexpected performance data in profiling-disabled test'
    row.update(status='PASS', correctness='passed', clock_acceptance=acceptance,
               profiling_enabled=False, correctness_repeats=12, summary_file=str(report_file))

changed = []
save()
try:
    assert hashlib.sha256(pathlib.Path(cfg['test_script']).read_bytes()).hexdigest() == cfg['test_script_sha256']
    fixed_runtime=root/'runtime'
    expected={'impls/ep/dispatch_ep16.hpp':'acd42fce60f1483f01fad30fb42bbdc1770a23358609c9b3bc5695267fe8e3cb','layout/ep/ep16_hybrid.hpp':'4f877583484263f8b24eeb253b2298c8a3fd76199152c8b26ae8604175ee4ef8'}
    for relative,digest in expected.items():
        path=fixed_runtime/'lib/python3.11/site-packages/deep_ep/include/deep_ep'/relative
        assert hashlib.sha256(path.read_bytes()).hexdigest()==digest
    state.update(host='90.90.93.79',published_candidate_revision=cfg['revision'],published_headers_sha256=expected,stage='occupancy_before_launch')
    save()
    idle_deadline=time.monotonic()+180
    idle_samples=0
    while time.monotonic()<idle_deadline:
        idle_samples=idle_samples+1 if occupancy(0) else 0
        state['consecutive_idle_samples']=idle_samples
        save()
        if idle_samples==2:break
        time.sleep(2 if idle_samples else 5)
    assert idle_samples==2,'No consecutive idle window within 180 seconds; no test launched'
    # Verify the selected complete CANN installation before spawning 16 ranks.
    # This catches missing operator packages without touching the P2 kernel path.
    probe = ("import json, pathlib, torch, torch_npu, deep_ep\n"
             "from deep_ep import _native\n"
             "assert pathlib.Path(torch_npu.__file__).is_file()\n"
             "assert hasattr(torch, 'npu')\n"
             "torch.npu.set_device(0)\n"
             "weights=torch.arange(1, 9, dtype=torch.float32, device='npu') / 32\n"
             "torch.npu.synchronize()\n"
             "assert weights.cpu().tolist() == [i/32 for i in range(1, 9)]\n"
             "print(json.dumps({'status':'PASS','range_preflight':'PASS','cann':" + repr(cfg['cann']) + "}))")
    pre_env = dict(os.environ)
    pre_env.update(PYTHONPATH=cfg['test_deps'] + ':' + str(root/'runtime/lib/python3.11/site-packages'),
                   ASCEND_HOME_PATH=cfg['cann'], ASCEND_OPP_PATH=cfg['cann']+'/opp',
                   ASCEND_AICPU_PATH=cfg['cann'], ASCEND_TOOLKIT_HOME=cfg['cann'],
                   SHMEM_ROOT=cfg['sdk'], TORCH_DEVICE_BACKEND_AUTOLOAD='0')
    pre_env['LD_LIBRARY_PATH'] = ':'.join(cfg['library_paths']) + ':' + cfg['cann'] + '/lib64:' + pre_env.get('LD_LIBRARY_PATH','')
    pre_cmd = ('set -e; source ' + shlex.quote(cfg['cann'] + '/set_env.sh') +
               ' >/dev/null 2>&1; export ASCEND_HOME_PATH=' + shlex.quote(cfg['cann']) +
               ' ASCEND_OPP_PATH=' + shlex.quote(cfg['cann'] + '/opp') +
               ' ASCEND_AICPU_PATH=' + shlex.quote(cfg['cann']) +
               ' ASCEND_TOOLKIT_HOME=' + shlex.quote(cfg['cann']) +
               ' PYTHONPATH=' + shlex.quote(pre_env['PYTHONPATH']) +
               ' LD_LIBRARY_PATH=' + shlex.quote(pre_env['LD_LIBRARY_PATH']) +
               '; ' + shlex.join([cfg['python'], '-c', probe]))
    pre = subprocess.run(['bash','--noprofile','--norc','-c',pre_cmd], capture_output=True, text=True,
                         env=pre_env, cwd=root, timeout=60)
    state['range_preflight_stdout'] = clean(pre.stdout)[-500:]
    state['range_preflight_stderr'] = clean(pre.stderr)[-500:]
    if pre.returncode != 0:
        raise RuntimeError('Range preflight failed: ' + state['range_preflight_stderr'])
    state['range_preflight'] = 'PASS'
    state['profiling_enabled'] = False
    state['test_script_sha256'] = cfg['test_script_sha256']
    save()
    import ipaddress
    target_mac=pathlib.Path('/sys/class/net/enP1s107f0/address').read_text().strip()
    gid=pathlib.Path('/sys/class/infiniband/hrn5_7/ports/1/gids/1').read_text().strip()
    mapped=ipaddress.IPv6Address(gid).ipv4_mapped
    assert mapped is not None and int(mapped)!=0,'No IPv4 GID1'
    target_ip=str(mapped)
    for iface in ('ens100f0', 'ens101f0', 'ens102f0', 'ens103f0',
                  'enP1s104f0', 'enP1s105f0', 'enP1s106f0'):
        q = subprocess.run(['ip', '-j', 'neigh', 'show', 'to', target_ip, 'dev', iface],
                           capture_output=True, text=True, check=True)
        prior = json.loads(q.stdout)
        if prior and any(item.get('state') != ['FAILED'] for item in prior):
            assert all(item.get('lladdr') == target_mac for item in prior)
            continue
        subprocess.run(['ip', 'neigh', 'replace', target_ip, 'lladdr',
                        target_mac, 'nud', 'permanent', 'dev', iface],
                       capture_output=True, check=True)
        changed.append(iface)
    command = json.loads((root/'payload/command.json').read_text())
    for variant, batch in (('candidate',512),):
        if not occupancy(120):
            state['stopped_for_occupancy'] = True
            break
        name = f'{variant}-bs{batch}-m512-p2stagesubmit79-v3'
        case_dir = d / name
        case_dir.mkdir()
        row = {'variant': variant, 'batch': batch, 'status': 'RUNNING',
               'source_dirty': variant == 'candidate', 'started': time.time()}
        state['stage'] = f'{variant}.bs{batch}'
        state['cases'].append(row)
        save()
        args = list(command['argv'])
        args[0] = cfg['python']
        args[2] = cfg['test_script']
        args.append('--skip-perf-test')
        args.extend(['--correctness-repeats','12'])
        if '--clock-align-replays' in args:
            args[args.index('--clock-align-replays')+1]='3'
        else:
            args.extend(['--clock-align-replays','3'])
        for key, value in {'--master-port':'28972','--shmem-port':'28973','--num-tokens': str(batch), '--num-max-tokens-per-rank': '512',
                           '--output-dir': str(case_dir / 'output'), '--run-name': name,
                           '--clock-align-lead-us': '10000000',
                           '--clock-align-interval-us': '1000'}.items():
            args[args.index(key) + 1] = value
        exports = dict(command['exports'])
        exports.pop('LD_LIBRARY_PATH',None)
        exports.update(MASTER_PORT='28972',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:28973',PYTHONPATH=cfg['test_deps']+':'+str(fixed_runtime/'lib/python3.11/site-packages'),DEEPEP_UBX_RDMA_GID_INDEX='1',
                       DEEPEP_LL_RUN_REVISION=cfg[variant + '_revision'],
                       DEEPEP_LL_RUN_DIRTY='1' if variant == 'candidate' else '0',
                       EP_JIT_CACHE_DIR=str(d / 'candidate-jit-cache'),
                       OUTPUT_DIR=str(case_dir / 'output'), ASCEND_HOME_PATH=cfg['cann'],
                       SHMEM_ROOT=cfg['sdk'], TORCH_DEVICE_BACKEND_AUTOLOAD='0',
                       SHMEM_LOG_PATH=str(case_dir / 'shmem-logs'))
        (case_dir / 'shmem-logs').mkdir()
        (case_dir / 'command.json').write_text(json.dumps({'argv': args, 'exports': exports}, indent=2))
        prefix = ('set -e\nsource ' + shlex.quote(cfg['cann'] + '/set_env.sh') +
                  ' >/dev/null 2>&1\nunset PYTHONPATH RANK WORLD_SIZE LOCAL_RANK DEEPEP_LL_INIT_TRACE\n'
                  'unset LD_PRELOAD\nulimit -Sn 65536\n')
        for key, value in exports.items():
            prefix += 'export ' + key + '=' + shlex.quote(value) + '\n'
        prefix += 'export LD_LIBRARY_PATH='+shlex.quote(':'.join(cfg['library_paths']))+':${LD_LIBRARY_PATH:-}\n'
        with (case_dir / 'stdout.log').open('w') as out, (case_dir / 'stderr.log').open('w') as err:
            p = subprocess.Popen(['bash', '--noprofile', '--norc', '-c', prefix + shlex.join(args)],
                                 stdout=out, stderr=err, cwd=case_dir, start_new_session=True)
            row['pid'] = p.pid
            save()
            try:
                launch_deadline = time.monotonic() + 600
                row['occupancy_samples'] = 0
                while p.poll() is None:
                    if time.monotonic() >= launch_deadline:
                        raise subprocess.TimeoutExpired(p.args, 600)
                    foreign = foreign_npu_processes(p.pid)
                    row['occupancy_samples'] += 1
                    if p.poll() is not None:
                        break
                    if foreign:
                        row['external_interference'] = foreign
                        state['stopped_for_interference'] = True
                        save()
                        raise subprocess.TimeoutExpired(p.args, 600)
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
        row['posttest_idle'] = occupancy(10)
        save()
        if state.get('stopped_for_interference'):
            break
        if 'Graph replay profiler saw' in row.get('error', ''):
            state['stopped_for_profiler'] = True
            break
        if not row['posttest_idle']:
            state['stopped_for_occupancy'] = True
            break
    state['stage'] = 'finished'
    state['status'] = 'PASS' if len(state['cases']) == 1 and all(row['status'] == 'PASS' for row in state['cases']) and not state.get('stopped_for_occupancy') else 'INCOMPLETE_OR_FAILED'
except Exception as exc:
    state.update(status='SETUP_OR_EXECUTION_ERROR', error=type(exc).__name__ + ': ' + str(exc)[:500])
finally:
    failures = []
    for iface in changed:
        p = subprocess.run(['ip', 'neigh', 'del', target_ip, 'dev', iface], capture_output=True)
        if p.returncode:
            failures.append(iface)
    state['neighbor_cleanup'] = {'removed': changed, 'failures': failures}
    if failures:
        state['status'] = 'CLEANUP_ERROR'
    save()

brief = {key: state.get(key) for key in ('status', 'host', 'diagnostic_only', 'local_fix',
                                        'candidate_revision', 'baseline_revision',
                                        'fixed_header_sha256', 'published_candidate_revision', 'published_headers_sha256', 'stopped_for_occupancy', 'stopped_for_profiler',
                                        'cases', 'neighbor_cleanup', 'stopped_for_interference', 'error', 'profiling_enabled', 'previous_v8_status', 'passed_baseline_summary') if key in state}
for row in brief['cases']:
    row.pop('pid', None)
print(json.dumps(brief, separators=(',', ':')))

if state['status'] != 'PASS':
    raise SystemExit(1)
