import json
import pathlib
import subprocess
import base64
import hashlib

from transport import find_ssh

REMOTE = r'''
import hashlib
import base64
import json
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import time

root = pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host84-v1')
old = root / 'll-st-bs32-m256-clock-v1'
cfg = json.loads((old / 'prepare-receipt.json').read_text())
assert cfg['status'] == 'PREPARED'
name = 'candidate-bs128-m512-rdmaraw-fix-v4'
d = root / name
runtime = root / 'rdmaraw-runtime-fix-v4'
assert not d.exists() and not runtime.exists(), 'Prior diagnostic exists; inspect it before retrying'
d.mkdir()
test_script = d / 'source/tests/elastic/test_ep_low_latency.py'
test_script.parent.parent.mkdir(parents=True)
shutil.copytree(root / 'source-v2/tests/elastic', test_script.parent)
test_script.write_bytes(base64.b64decode(TEST_SCRIPT_B64))
test_script.with_name('test_dispatch.py').write_bytes(base64.b64decode(TEST_DISPATCH_B64))
assert hashlib.sha256(test_script.read_bytes()).hexdigest() == '586d760db667e3ffca4c7e289a304c2043c6a53a327ec042cad458199c163e6a'
receipt = d / 'diagnostic-receipt.json'
state = {'status': 'RUNNING', 'diagnostic_only': True, 'revision': cfg['revision'],
         'batch': 128, 'capacity': 512, 'probe': 'sender_stage_vs_remote_after_quiet',
         'neighbor_cleanup': None}

def save():
    receipt.write_text(json.dumps(state, indent=2))

def idle(wait=120):
    p = subprocess.run(['python3', str(old / 'check_npu_status.py'), str(old / 'env_list.json'),
                        '--wait-timeout', str(wait), '--interval', '5'], capture_output=True, text=True, timeout=wait + 30)
    assert p.returncode == 0, 'NPU occupancy check failed: ' + p.stdout[-450:]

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
    idle(180)
    assert hashlib.sha256(test_script.read_bytes()).hexdigest() == '586d760db667e3ffca4c7e289a304c2043c6a53a327ec042cad458199c163e6a'
    shutil.copytree(pathlib.Path(cfg['python']).parent.parent, runtime, symlinks=True)
    header = runtime / 'lib/python3.11/site-packages/deep_ep/include/deep_ep/impls/ep/dispatch_ep16.hpp'
    src = header.read_text()
    old_target = '        const uint64_t target = mem.recv + uint64_t(descriptor >> 4U) * L::kLocalSlotBytes;'
    new_target = ('        const uint64_t target = uint64_t(peer) * 1024U + mem.recv +\n'
                  '                                uint64_t(descriptor >> 4U) * L::kLocalSlotBytes;')
    assert src.count(old_target) == 1, 'Unexpected EP16 RDMA target expression'
    src = src.replace(old_target, new_target)
    state['local_fix'] = 'add peer rank x 1024-byte bias to RDMA target offset'
    edits = [
        ('    uint32_t lastSelection = 0U;\n',
         '    uint32_t lastSelection = 0U;\n'
         '    uint64_t diagSource = 0U, diagTarget = 0U;\n'
         '    bool diagHave = false;\n'),
        ('        sources[batch] = offset;\n        targets[batch++] = target;\n',
         '        if (!diagHave) { diagSource = offset; diagTarget = target; diagHave = true; }\n'
         '        sources[batch] = offset;\n        targets[batch++] = target;\n'),
        ('    if (batch) Ep16PostRdmaBatch(queue, scratch, sources, targets, batch, L::kLocalSlotBytes);\n}',
         '    if (batch) Ep16PostRdmaBatch(queue, scratch, sources, targets, batch, L::kLocalSlotBytes);\n'
         '    if (diagHave) {\n'
         '        EP_DEVICE_ASSERT(rdma::quiet(queue, scratch) == rdma::Status::success);\n'
         '        using Wire = typename L::Wire;\n'
         '        const uint64_t source = stage + diagSource + Wire::kIdentityTrailerPhysical;\n'
         '        const uint64_t target = ctx.view.peer_words[peer] + diagTarget - uint64_t(peer) * 1024U + Wire::kIdentityTrailerPhysical;\n'
         '        auto* srcUb = w + L::kLocalIndexOffset + kEp16ControlScratch + 64U;\n'
         '        auto* dstUb = w + L::kLocalIndexOffset + kEp16ControlScratch + 128U;\n'
         '        asc_copy_gm2ub_align(srcUb, reinterpret_cast<__gm__ uint8_t*>(source), 1U, 32U, 0U, 0U, false, asc_load_l2_cache_mode::NOTALLOC_CLEAN, 32U, 32U);\n'
         '        asc_copy_gm2ub_align(dstUb, reinterpret_cast<__gm__ uint8_t*>(target), 1U, 32U, 0U, 0U, false, asc_load_l2_cache_mode::NOTALLOC_CLEAN, 32U, 32U);\n'
         '        asc_sync_notify(PIPE_MTE2, PIPE_S, EVENT_ID0); asc_sync_wait(PIPE_MTE2, PIPE_S, EVENT_ID0);\n'
         '        auto* sw = reinterpret_cast<__ubuf__ uint32_t*>(srcUb);\n'
         '        auto* dw = reinterpret_cast<__ubuf__ uint32_t*>(dstUb);\n'
         '        const uint32_t st = sw[0U], ss = sw[Wire::kIdentitySourceWord], sv = sw[Wire::kIdentityVersionWord];\n'
         '        const uint32_t dt = dw[0U], ds = dw[Wire::kIdentitySourceWord], dv = dw[Wire::kIdentityVersionWord];\n'
         '        AscendC::printf("EP16_RDMA_RAW rank=%u core=%u peer=%u slot=%llu st=%u ss=%u sv=%u dt=%u ds=%u dv=%u\\n",\n'
         '            ctx.view.rank, core, peer, diagTarget / L::kLocalSlotBytes, st, ss, sv, dt, ds, dv);\n'
         '    }\n'
         '}'),
    ]
    for needle, replacement in edits:
        assert src.count(needle) == 1, 'Unexpected source identity for RDMA raw probe'
        src = src.replace(needle, replacement)
    header.write_text(src)
    state['header_sha256'] = hashlib.sha256(header.read_bytes()).hexdigest()
    save()
    args = list(json.loads((old / 'test-command.json').read_text())['argv'])
    args[0] = str(runtime / 'bin/python')
    args[2] = str(test_script)
    for key, value in {'--num-tokens': '128', '--num-max-tokens-per-rank': '512',
                       '--output-dir': str(d / 'output'), '--run-name': name,
                       '--master-port': '25962', '--shmem-port': '25963',
                       '--clock-align-lead-us': '10000000', '--clock-align-interval-us': '1000'}.items():
        args[args.index(key) + 1] = value
    exports = dict(json.loads((old / 'test-command.json').read_text())['exports'])
    exports.update(DEEPEP_UBX_RDMA_GID_INDEX='1', DEEPEP_LL_RUN_REVISION=cfg['revision'],
                   DEEPEP_LL_RUN_DIRTY='1', EP_JIT_CACHE_DIR=str(root / 'rdmaraw-jit-cache-fix-v4'),
                   OUTPUT_DIR=str(d / 'output'), ASCEND_HOME_PATH=cfg['cann'], SHMEM_ROOT=cfg['sdk'],
                   TORCH_DEVICE_BACKEND_AUTOLOAD='0', SHMEM_LOG_PATH=str(d / 'shmem-logs'),
                   MASTER_PORT='25962', DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:25963')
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
    import re
    lines = (d / 'stdout.log').read_text(errors='replace') + (d / 'stderr.log').read_text(errors='replace')
    pattern = re.compile(r'EP16_RDMA_RAW rank=(\d+) core=(\d+) peer=(\d+) slot=(\d+) st=(\d+) ss=(\d+) sv=(\d+) dt=(\d+) ds=(\d+) dv=(\d+)')
    records = [tuple(map(int, match.groups())) for match in pattern.finditer(lines)]
    state['raw_probe'] = {
        'records': len(records),
        'valid_source': sum(ss == rank and sv == 1 and st < 128 for rank, core, peer, slot, st, ss, sv, dt, ds, dv in records),
        'matching_target': sum((st, ss, sv) == (dt, ds, dv) for rank, core, peer, slot, st, ss, sv, dt, ds, dv in records),
        'examples': [dict(rank=r, core=c, peer=p, slot=q, source=[st, ss, sv], target=[dt, ds, dv])
                     for r, c, p, q, st, ss, sv, dt, ds, dv in records[:12]],
    }
    state['shmem_errors'] = []
    for log in sorted((d / 'shmem-logs').rglob('*.log'))[:64]:
        errors = [line[:400] for line in log.read_text(errors='replace').splitlines()
                  if 'error' in line.lower() or 'connect failed' in line.lower()]
        if errors:
            state['shmem_errors'].append({'file': log.name, 'first_errors': errors[:4]})
        if len(state['shmem_errors']) >= 6:
            break
    state['status'] = 'DIAGNOSTIC_DONE' if records else 'NO_RDMA_RECORDS'
    if not records:
        state['stderr_tail'] = (d / 'stderr.log').read_text(errors='replace')[-900:]
    save()
    p = subprocess.run(['python3', str(old / 'check_npu_status.py'), str(old / 'env_list.json'),
                        '--wait-timeout', '0'], capture_output=True, text=True, timeout=30)
    state['post_occupancy_rc'] = p.returncode
    save()
except Exception as exc:
    state['status'] = 'SETUP_OR_EXECUTION_ERROR'
    state['error'] = str(exc)[:500]
finally:
    failures = []
    for iface in changed:
        failures.append(iface)
    state['neighbor_cleanup'] = {'removed': changed, 'failures': failures}
    if failures:
        state['status'] = 'CLEANUP_ERROR'
    save()

brief = {key: state.get(key) for key in ['status', 'diagnostic_only', 'revision', 'batch',
                                        'probe', 'local_fix', 'exit_code', 'elapsed_seconds', 'raw_probe',
                                        'post_occupancy_rc', 'phases', 'neighbor_cleanup', 'error',
                                        'stderr_tail', 'shmem_errors'] if key in state}
print(json.dumps(brief, separators=(',', ':')))
'''

source_path = '/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/baseline-source/tests/elastic/test_ep_low_latency.py'
source = subprocess.run([*find_ssh('90.90.93.184'), 'cat ' + source_path],
                        capture_output=True, timeout=90, check=True).stdout
assert hashlib.sha256(source).hexdigest() == '586d760db667e3ffca4c7e289a304c2043c6a53a327ec042cad458199c163e6a'
helper = subprocess.run([*find_ssh('90.90.93.184'), 'cat ' + source_path.replace('test_ep_low_latency.py', 'test_dispatch.py')],
                        capture_output=True, timeout=90, check=True).stdout
assert helper and len(helper) < 300000
remote = ('TEST_SCRIPT_B64 = ' + repr(base64.b64encode(source).decode('ascii')) + '\n' +
          'TEST_DISPATCH_B64 = ' + repr(base64.b64encode(helper).decode('ascii')) + '\n' + REMOTE)
result = subprocess.run([*find_ssh('90.90.93.84'), 'python3 -'], input=remote,
                        text=True, capture_output=True, timeout=900)
if result.returncode:
    raise RuntimeError('Remote diagnostic failed: ' + result.stderr[-500:])
print(result.stdout.strip())
