"""只读检查本次 CANN 9.3 短测的首个错误、对应 PID plog 和清理结果。"""
import json
import concurrent.futures
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HYBRID_INSPECTION = globals().get('HYBRID_INSPECTION', False)
TOOLKIT_INSPECTION = globals().get('TOOLKIT_INSPECTION', False)


def clean(line, limit=500):
    return line[:limit] if not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I) else '[redacted]'


def tail(path, limit):
    with path.open('rb') as stream:
        size = path.stat().st_size
        stream.seek(max(0, size - limit))
        return stream.read(limit).decode(errors='replace'), size > limit


def main():
    receipt_name = 'dispatch-ab-smoke8-cann93-cann92-runtime-preload-result.json' if HYBRID_INSPECTION else 'dispatch-ab-smoke8-cann93-result.json'
    if TOOLKIT_INSPECTION:
        receipt_name = 'dispatch-ab-smoke8-cann93-cann92-runtime-preload-toolkit-result.json'
    receipt = json.loads((ROOT / 'run/scripts' / receipt_name).read_text())
    expected = 'dispatch-ab-smoke8-cann93-cann92rt-preload-20261204_233056' if HYBRID_INSPECTION else 'dispatch-ab-smoke8-cann93-20261204_224359'
    if TOOLKIT_INSPECTION:
        expected = 'dispatch-ab-smoke8-cann93-cann92rt-preload-toolkit-20261204_233839'
    assert receipt['status'] == 'failed' and receipt['run_id'] == expected
    assert receipt['failed_stage'] == 'collect_smoke'
    output = Path(receipt['output'])
    assert output == ROOT / 'run' / receipt['run_id']
    log, truncated = tail(output / 'torchrun.log', 16777216)
    lines = log.splitlines()
    errors = [line for line in lines if re.search(r'ERROR|Error|Exception|error:|EZ[0-9]+|E[0-9]{5}|failed|unsupported|not support', line)]
    pids = sorted({int(pid) for pid in re.findall(r'\(PID:\s*(\d+)', log)})
    assert len(pids) <= 16, 'unexpected_process_count'
    ranks = []
    for path in sorted(output.glob('rank-*.json')):
        row = json.loads(path.read_text())
        ranks.append(dict(rank=row['rank'], stage=row['stage'], status=row['status'],
                          error=row.get('error', ''), cleanup=row.get('cleanup'),
                          cleanup_completed=row.get('cleanup_completed')))
    plog = []
    for pid in pids:
        files, relevant, first_context = [], [], []
        for base in (Path('/root/ascend/log/debug/plog'), Path('/root/ascend/log/run/plog')):
            for path in sorted(base.glob('plog-' + str(pid) + '_*'))[-3:]:
                if not path.is_file():
                    continue
                raw, cut = tail(path, 4194304)
                rows = raw.splitlines()
                files.append(dict(name=path.name, truncated=cut))
                indices = [i for i, line in enumerate(rows) if '[ERROR]' in line or re.search(r'\b(?:ERROR|error:)\b', line)]
                if indices and not first_context:
                    i = indices[0]
                    first_context.extend(clean(line) for line in rows[max(0, i - 1):i + 3])
                relevant.extend(clean(rows[i]) for i in indices[:4])
        plog.append(dict(pid=pid, process_still_present=(Path('/proc') / str(pid)).exists(),
            files_scanned=files, first_error_context=first_context,
            first_errors=list(dict.fromkeys(relevant))[:6]))
    result = dict(status='passed', inspection_complete=True, read_only=True, run_id=receipt['run_id'],
        torchrun_log_truncated=truncated, error_excerpt=[clean(line) for line in list(dict.fromkeys(errors))[:22]],
        ranks=ranks, plog=plog, npu_tests_restarted=False, processes_terminated=False,
        prior_all_8_devices_idle_after=receipt['all_8_devices_idle_after'])
    if HYBRID_INSPECTION:
        result['plog'] = result['plog'][:2]
        result['error_excerpt'] = result['error_excerpt'][:8]
        saved = [json.loads(p.read_text()) for p in sorted(output.glob('rank-*.json'))]
        result['loaded_libraries_before_device_initialization'] = saved[0].get('loaded_runtime_libraries')
        result['loaded_libraries_before_ep_buffer'] = saved[0].get('loaded_runtime_libraries_before_ep_buffer')
        result['same_library_maps_across_ranks'] = all(row.get('loaded_runtime_libraries') == saved[0].get('loaded_runtime_libraries') for row in saved)
        pid_devices = {int(pid):int(device) for pid, device in re.findall(r'\(PID:\s*(\d+),\s*Device:\s*(\d+)', log)}
        device_errors = []
        for pid, device in sorted(pid_devices.items())[:2]:
            for base in (Path('/root/ascend/log/debug/device-' + str(device)), Path('/root/ascend/log/run/device-' + str(device))):
                for path in sorted(base.glob('device-' + str(pid) + '_*'))[-3:]:
                    if path.is_file():
                        raw, cut = tail(path, 4194304)
                        selected = [clean(line) for line in raw.splitlines() if '[ERROR]' in line and any(name in line for name in ('HCCL','AicpuChannel','uniqueId','libccl_kernel'))]
                        if selected:
                            device_errors.append(dict(path=str(path), truncated=cut, errors=list(dict.fromkeys(selected))[:6]))
        result['device_errors'] = device_errors[:2]
        references = []
        for relative in ('third-party/deep-jit/include/deep_jit/backend/ascend/backend.hpp',
                         '.exp-validation/dispatch-backend-cann93/source/third-party/deep_jit/include/deep_jit/backend/ascend/backend.hpp'):
            path = ROOT / relative
            rows = path.read_text().splitlines()
            for i, line in enumerate(rows):
                if 'ASCEND_HOME_PATH' in line:
                    references.append(dict(path=str(path), start_line=max(0,i-8)+1,
                        context=[line[:280] for line in rows[max(0,i-8):i+36]]))
        result['jit_home_path_configuration'] = references
    if TOOLKIT_INSPECTION:
        result.pop('jit_home_path_configuration', None)
        result['hybrid_toolkit'] = receipt.get('hybrid_toolkit')
        def occupant(device):
            p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12)
            active = sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)', p.stdout.decode(errors='replace'))})
            rows = []
            for pid in active[:16]:
                proc = Path('/proc') / str(pid)
                row = dict(pid=pid, belongs_to_failed_run=pid in pids, host_process_present=proc.exists())
                try:
                    row['process_name'] = (proc / 'comm').read_text().strip()[:60]
                except OSError:
                    pass
                rows.append(row)
            return dict(device=device, query_exit_code=p.returncode, processes=rows)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            result['current_occupants'] = list(pool.map(occupant, range(8)))
    (output / 'failure-inspection.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
