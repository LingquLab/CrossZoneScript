"""只读核对失败窗口的设备日志、AICPU 内核位置及驱动版本，不重跑。"""
import datetime
import hashlib
import itertools
import json
from pathlib import Path
import re

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/mnt/share/chenxu/cann-9.3.0')


def clean(line):
    return line[:650] if not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I) else '[redacted]'


def read_tail(path, limit):
    size = path.stat().st_size
    with path.open('rb') as stream:
        stream.seek(max(0, size - limit))
        return stream.read(limit).decode(errors='replace'), size > limit


def main():
    output = ROOT / 'run/dispatch-ab-smoke8-cann93-20261204_224359'
    inspection = json.loads((output / 'failure-inspection.json').read_text())
    pids = [row['pid'] for row in inspection['plog'] if row['pid'] != 3107907]
    result = dict(status='passed', inspection_complete=True, read_only=True,
        run_id=inspection['run_id'], npu_tests_restarted=False, processes_terminated=False)
    driver = Path('/usr/local/Ascend/driver/version.info')
    if driver.is_file() and driver.stat().st_size <= 65536:
        result['driver_version'] = [clean(line) for line in driver.read_text(errors='replace').splitlines()
            if re.match(r'(?i)^(version|innerversion|compatible|firmware|package)', line.strip())][:12]
    libraries = []
    for root in (CANN, Path('/home/Ascend/cann-9.2.0'), Path('/usr/local/Ascend/driver')):
        for pattern in ('lib64/*ccl_kernel*', 'aarch64-linux/lib64/*ccl_kernel*',
                        'lib64/device/*ccl*', 'aarch64-linux/lib64/device/*ccl*'):
            for path in root.glob(pattern):
                if path.is_file():
                    libraries.append(dict(path=str(path), realpath=str(path.resolve()),
                        bytes=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    result['aicpu_library_candidates'] = libraries
    host_context = []
    for pid in pids[:2]:
        for base in (Path('/root/ascend/log/debug/plog'), Path('/root/ascend/log/run/plog')):
            for path in sorted(base.glob('plog-' + str(pid) + '_*'))[-3:]:
                if path.is_file():
                    raw, _ = read_tail(path, 4194304)
                    matching = [clean(line) for line in raw.splitlines()
                        if re.search(r'libccl_kernel|RunAicpuChannelInitV2|[Ll]oad.*[Ss]o|[Ss]o.*[Pp]ath|[Vv]ersion', line)]
                    host_context += matching[:10]
    result['host_library_context'] = list(dict.fromkeys(host_context))[:18]
    roots = [Path(p) for p in ('/root/ascend/log/debug', '/root/ascend/log/run', '/var/log/npu/slog')]
    inventory, files = [], set()
    for base in roots:
        if not base.is_dir():
            continue
        inventory.append(dict(root=str(base), directories=[p.name for p in itertools.islice(base.iterdir(), 80) if p.is_dir()][:32]))
        for pattern in ('device*/*.log', 'device*/*/*.log', 'device*/*.txt', 'device*.log'):
            files.update(p for p in itertools.islice(base.glob(pattern), 2048) if p.is_file())
    # 只检查本轮时间附近的设备日志；未命中不推断没有设备错误。
    moment = datetime.datetime(2026, 12, 4, 22, 44, 59).timestamp()
    files = sorted((p for p in files if p.stat().st_mtime >= moment - 120), key=lambda p:p.stat().st_mtime, reverse=True)[:32]
    records = []
    for path in files:
        raw, cut = read_tail(path, 4194304)
        rows = raw.splitlines()
        selected = []
        for index, line in enumerate(rows):
            window = bool(re.search(r'2026[-/]12[-/]04[- T]22:44:5[0-9]', line))
            subject = bool(re.search(r'RunAicpuChannelInitV2|HCCL|HCOMM|AICPU|aicpu|libccl|ERROR|error', line))
            if window and subject:
                selected.extend(clean(row) for row in rows[max(0,index-1):index+2])
        if selected:
            records.append(dict(path=str(path), truncated=cut, context=list(dict.fromkeys(selected))[:12]))
    result.update(device_log_inventory=inventory, device_files_scanned=len(files),
        device_error_window='2026-12-04 22:44:50..59', device_log_matches=records[:10])
    (output / 'aicpu-inspection.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
