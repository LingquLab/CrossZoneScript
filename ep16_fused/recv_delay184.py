import json
import pathlib
import subprocess

from transport import find_ssh

REMOTE = r'''
import hashlib
import json
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import time

root = pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
cfg = json.loads((root / 'prepare-receipt.json').read_text())
assert cfg['status'] == 'PREPARED'
old = pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')
name = 'candidate-bs128-m512-recvdelay-v1'
d = root / name
runtime = root / 'recvdelay-runtime-v1'
assert not d.exists() and not runtime.exists(), 'Prior diagnostic exists; inspect it before retrying'
d.mkdir()
receipt = d / 'diagnostic-receipt.json'
state = {'status': 'RUNNING', 'diagnostic_only': True, 'revision': cfg['candidate_revision'],
         'batch': 128, 'capacity': 512, 'delay_cycles': 50000000, 'neighbor_cleanup': None}

def save():
    receipt.write_text(json.dumps(state, indent=2))

def idle():
    p = subprocess.run(['python3', str(old / 'check_npu_status.py'), str(old / 'env_list.json'),
                        '--wait-timeout', '120', '--interval', '5'], capture_output=True, text=True, timeout=150)
    assert p.returncode == 0, 'NPU occupancy check failed'

def progress():
    output = d / 'output' / name / 'case_00000' / 'normal'
    phases = {}
    for path in output.glob('progress_rank_*.jsonl'):
        entries = []
        for line in path.read_text(errors='replace').splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                pass
        phases[path.stem] = [e.get('phase') for e in entries]
    return phases

changed = []
save()
try:
    idle()
    assert hashlib.sha256(pathlib.Path(cfg['test_script']).read_bytes()).hexdigest() == cfg['test_script_sha256']
    shutil.copytree(pathlib.Path(cfg['candidate_python']).parent.parent, runtime, symlinks=True)
    header = runtime / 'lib/python3.11/site-packages/deep_ep/include/deep_ep/impls/ep/dispatch_ep16.hpp'
    src = header.read_text()
    needle = '    epoch.ReleaseInput();\n    Ep16ReceiverIo<L> io{w, &ctx};'
    replacement = ('    epoch.ReleaseInput();\n'
                   '    const uint64_t diag_begin = AscendC::GetSystemCycle();\n'
                   '    while (AscendC::GetSystemCycle() - diag_begin < 50000000ULL) {}\n'
                   '    Ep16ReceiverIo<L> io{w, &ctx};')
    assert src.count(needle) == 1
    header.write_text(src.replace(needle, replacement))
    state['header_sha256'] = hashlib.sha256(header.read_bytes()).hexdigest()
    save()
    assert pathlib.Path('/sys/class/net/enP1s107f0/address').read_text().strip() == '94:0e:e7:1f:da:e2'
    for iface in ['ens100f0', 'ens101f0', 'ens102f0', 'ens103f0',
                  'enP1s104f0', 'enP1s105f0', 'enP1s106f0']:
        q = subprocess.run(['ip', '-j', 'neigh', 'show', 'to', '30.30.30.124', 'dev', iface],
                           capture_output=True, text=True, check=True)
        prior = json.loads(q.stdout)
        if prior and any(x.get('state') != ['FAILED'] for x in prior):
            assert all(x.get('lladdr') == '94:0e:e7:1f:da:e2' for x in prior)
            continue
        subprocess.run(['ip', 'neigh', 'replace', '30.30.30.124', 'lladdr',
                        '94:0e:e7:1f:da:e2', 'nud', 'permanent', 'dev', iface],
                       capture_output=True, check=True)
        changed.append(iface)
    args = list(json.loads((old / 'test-command-attempt9.json').read_text())['argv'])
    args[0] = str(runtime / 'bin/python')
    args[2] = cfg['test_script']
    for key, value in {'--num-tokens': '128', '--num-max-tokens-per-rank': '512',
                       '--output-dir': str(d / 'output'), '--run-name': name,
                       '--clock-align-lead-us': '10000000', '--clock-align-interval-us': '1000'}.items():
        args[args.index(key) + 1] = value
    exports = dict(json.loads((old / 'test-command-attempt9.json').read_text())['exports'])
    exports.update(DEEPEP_UBX_RDMA_GID_INDEX='1', DEEPEP_LL_RUN_REVISION=cfg['candidate_revision'],
                   DEEPEP_LL_RUN_DIRTY='0', EP_JIT_CACHE_DIR=str(root / 'recvdelay-jit-cache-v1'),
                   OUTPUT_DIR=str(d / 'output'), ASCEND_HOME_PATH=cfg['cann'], SHMEM_ROOT=cfg['sdk'],
                   TORCH_DEVICE_BACKEND_AUTOLOAD='0', SHMEM_LOG_PATH=str(d / 'shmem-logs'))
    (d / 'shmem-logs').mkdir()
    (d / 'command.json').write_text(json.dumps({'argv': args, 'exports': exports}, indent=2))
    prefix = ('set -e\nsource ' + shlex.quote(cfg['cann'] + '/set_env.sh') +
              ' >/dev/null 2>&1\nunset PYTHONPATH RANK WORLD_SIZE LOCAL_RANK DEEPEP_LL_INIT_TRACE\n'
              'ulimit -Sn 65536\n')
    for key, value in exports.items():
        prefix += 'export ' + key + '=' + shlex.quote(value) + '\n'
    idle()
    state['started'] = time.time()
    save()
    with (d / 'stdout.log').open('w') as out, (d / 'stderr.log').open('w') as err:
        p = subprocess.Popen(['bash', '--noprofile', '--norc', '-c', prefix + shlex.join(args)],
                             stdout=out, stderr=err, cwd=d, start_new_session=True)
        state['pid'] = p.pid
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
    state['exit_code'] = rc
    state['elapsed_seconds'] = round(time.time() - state['started'], 2)
    state['phases'] = progress()
    state['status'] = 'DIAGNOSTIC_DONE'
    save()
    idle()
except Exception as exc:
    state['status'] = 'SETUP_OR_EXECUTION_ERROR'
    state['error'] = str(exc)[:500]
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

brief = {key: state.get(key) for key in ['status', 'diagnostic_only', 'revision', 'batch',
                                        'delay_cycles', 'exit_code', 'elapsed_seconds',
                                        'phases', 'neighbor_cleanup', 'error'] if key in state}
print(json.dumps(brief, separators=(',', ':')))
if state['status'] != 'DIAGNOSTIC_DONE':
    raise SystemExit(1)
'''

result = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=REMOTE,
                        text=True, capture_output=True, timeout=900)
if result.returncode:
    raise RuntimeError('Remote diagnostic failed: ' + result.stderr[-500:])
print(result.stdout.strip())
