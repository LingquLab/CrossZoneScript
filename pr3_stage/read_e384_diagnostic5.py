"""读取BS32/T1第5轮的采样错误和该窗口私有JIT产物。"""
import argparse
import json
from pathlib import Path
import sys
import time

RUN_ID = 'ep32-perf-combine-urma6-R1-1c0fa8ac85'
WORKER = '3b281f0168dd951020b60ab2dd493b3ebe001f93766be397510be152b0536573'
CANDIDATE = '718e93f0fdfb5ff2d759bb2463849f94593a6a0a'

REMOTE = r'''
import hashlib
import itertools
import json
from pathlib import Path
import re

root = Path('/run/deepep-tilexr-pr3/out') / RUN_ID
config = json.loads((root / 'config.json').read_text())
assert config['run_id'] == RUN_ID and config['candidate'] == CANDIDATE and config['worker_sha256'] == WORKER
assert config['batches'] == [32] and config['timer_order'] == [1] and config['dispatch_urma_write'] is True
samples = root / 'samples'
header_root = samples / 'timer-store-drain-overlay/deep_gemm/include/deep_gemm'
headers = {}
for rel in ('mega_moe_timer_device.hpp', 'ep64_dispatch/native_timer.hpp'):
    path = header_root / rel
    if path.is_file() and path.stat().st_size < 32768:
        data = path.read_bytes()
        headers[rel] = dict(sha256=hashlib.sha256(data).hexdigest(),
                            has_end_probe=b'asc_store_dev(witness' in data)
cache = samples / 'timer-store-drain-jit'
sources = []
artifact_count = 0
for path in itertools.islice(cache.rglob('*'), 1500):
    if path.is_symlink() or not path.is_file():
        continue
    artifact_count += 1
    if len(sources) >= 16 or path.suffix not in ('.cpp', '.cc', '.cce', '.cu', '.i', '.ii'):
        continue
    if path.stat().st_size > 2097152:
        continue
    body = path.read_bytes()
    if b'mega_moe' not in body:
        continue
    mode = re.search(rb'(?m)^\s*#\s*define\s+DEEP_GEMM_(TILEXR_)?OP_MODE\s+(\d+)', body)
    sources.append(dict(file=str(path.relative_to(cache)), sha256=hashlib.sha256(body).hexdigest(),
        includes_dispatch=b'<deep_gemm/ep64_dispatch/mega_moe.hpp>' in body,
        includes_base=b'<deep_gemm/mega_moe.hpp>' in body,
        dispatch_timer_enabled=bool(re.search(rb'#\s*define\s+DEEP_GEMM_DISPATCH_TIMER\s+1\b', body)),
        mode=int(mode[2]) if mode else None))
print(json.dumps(dict(status='PASS', cache_exists=cache.is_dir(), artifacts_found=artifact_count,
    overlay_headers=headers, generated_sources=sources, dispatch_urma_write=config['dispatch_urma_write'])),flush=True)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True, help='JSON要求 stop_at_epoch，限定本轮诊断截止时间。')
    args = parser.parse_args()
    options = json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(options) == {'stop_at_epoch'} and time.time() + 120 < options['stop_at_epoch']
    runs = Path.cwd() / 'runs'
    output = args.args_file.resolve().parent
    execution = runs / 'pr3-pod2-e384-combine-timer-diagnostic-20261214/5/execution'
    old = json.loads((execution / 'e384-combine-diagnostic-summary.json').read_text(encoding='utf-8'))
    assert old['run_id'] == RUN_ID and old['worker_sha256'] == WORKER and old['workload_status'] == 'FAIL'
    records = [record for node in old['nodes'] for record in node['invalid_timer_records']]
    assert sorted(row['rank'] for row in records) == [12, 13]
    assert all(row['decoder_error_preserved'] for row in records)
    sys.path.insert(0, str(runs / 'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from deploy_four_direct import remote_script
    from session_ssh import HELPER

    prelude = f'RUN_ID = {RUN_ID!r}\nCANDIDATE = {CANDIDATE!r}\nWORKER = {WORKER!r}\n'
    with DirectSSH(output / 'read-only-logs', HELPER) as ssh:
        artifacts = ssh.run('7.248.102.66', remote_script(REMOTE, prelude), 'diagnostic5-jit', timeout=45)
    report = dict(status='PASS', purpose='read-only diagnostic evidence', run_id=RUN_ID,
                  npu_workloads_started=False, artifacts=artifacts,
                  combine_sample_errors=[dict(rank=row['rank'], error=row['error'][:350],
                     lanes=row['invalid_lanes'][:4], invalid_lane_count=len(row['invalid_lanes'])) for row in records])
    (output / 'diagnostic5-readback.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
