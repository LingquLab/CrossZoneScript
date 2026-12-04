"""只读取指定失败运行的 rank、同时间 plog 及当前进程归属，不执行设备工作负载。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import re
import subprocess
import sys


def main():
    root = Path('/home/c00996840/ai/ArcVexa')
    case = 'deepep-ascend-ep64-total256-h5120-e384-k6'
    folder = root / 'run/arcvexa' / RUN_ID / case / ('node-' + str(NODE))
    ranks = [json.loads(p.read_text()) for p in sorted(folder.glob('operator-rank-*.json'))]
    errors = {}
    for rank in ranks:
        error = rank.get('error', '')
        errors[error] = errors.get(error, 0) + 1
    inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                     environments=[dict(name='ep64-local', ssh='local')])
    p = subprocess.run([sys.executable, '-B', '-c', STATUS_SOURCE, '-'],
                       input=json.dumps(inventory).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    occupancy = json.loads(p.stdout)
    devices = [dict(id=d['id'], state=d['state']) for e in occupancy['environments'] for d in e['devices']]
    def process_info(device):
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        assert len(p.stdout) <= 65536
        pids = sorted({int(v) for v in re.findall(r'Process id\s*:\s*(\d+)', p.stdout.decode(errors='replace'))})
        rows = []
        for pid in pids[:12]:
            proc = Path('/proc') / str(pid)
            row = dict(pid=pid, host_process_present=proc.exists(), belongs_to_this_run=None)
            try:
                cmd = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                row['belongs_to_this_run'] = RUN_ID in cmd and ('_operator' in cmd or '_worker' in cmd)
                row['process_name'] = (proc / 'comm').read_text().strip()[:50]
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass
            rows.append(row)
        return dict(device=device, query_exit_code=p.returncode, processes=rows)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        processes = list(pool.map(process_info, [d['id'] for d in devices if d['state'] == 'busy']))
    result = dict(inspection_complete=True, read_only=True, observed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  rank_count=len(ranks), rank_errors=[dict(error=e[:450], count=n) for e, n in errors.items()],
                  samples=sum(len(r.get('samples', [])) for r in ranks),
                  current_devices=devices, safe_to_use=occupancy.get('safe_to_use') is True and p.returncode == 0,
                  busy_processes=processes, npu_tests_run=False)
    if NODE == 0:
        source = root / 'third_party/DeepEP-Ascend/csrc/kernels/comm/hcomm.hpp'
        result['failure_call'] = dict(file=str(source), line=229, statement=source.read_text().splitlines()[228].strip())
        summary = Path(SUMMARY)
        records = json.loads(summary.read_text())
        node_log = summary.parent / records[0]['nodes'][0]['log']
        with node_log.open('rb') as f:
            text = f.read(2 * 1024 * 1024).decode(errors='replace')
        pids = sorted(set(re.findall(r'\bpid:\s*(\d+)\b', text)))[:16]
        matches, scanned = [], []
        for base in (Path('/root/ascend/log/debug/plog'), Path('/root/ascend/log/run/plog')):
            if not base.is_dir():
                continue
            candidates = [p for p in base.glob('*') if p.is_file() and any(re.search(r'(?<!\d)' + pid + r'(?!\d)', p.name) for pid in pids)]
            for path in sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)[:8]:
                with path.open('rb') as f:
                    f.seek(max(0, path.stat().st_size - 512 * 1024))
                    lines = f.read(512 * 1024).decode(errors='replace').splitlines()
                scanned.append(path.name)
                for line in lines:
                    if re.search(r'19:03:|19:04:', line) and re.search(r'GetListenPort|not support|NOT_SUPPORT|HcommEndpoint|\[ERROR\]', line, re.I):
                        if not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I):
                            matches.append(line[:380])
        result['plog'] = dict(rank_pids=pids, files_scanned=scanned[:8], relevant_lines=list(dict.fromkeys(matches))[:8])
        for name in ('hcomm', 'hccl'):
            info = Path('/home/Ascend/cann-9.2.0/share/info') / name / 'version.info'
            result[name + '_version'] = [line for line in info.read_text().splitlines() if line.startswith(('Version=', 'timestamp='))]
        driver = Path('/usr/local/Ascend/driver/version.info')
        result['driver_version'] = [line for line in driver.read_text().splitlines() if line.startswith(('Version=', 'package_version='))]
    print(json.dumps(result))


if __name__ == '__main__':
    main()
