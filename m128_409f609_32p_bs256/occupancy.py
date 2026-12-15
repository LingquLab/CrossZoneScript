"""Host occupancy probe plus timestamped local ownership evidence for partial groups."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent.parent
HOST_TASK = ROOT / 'ownership'


def safe(s):
    s = re.sub(r'(https?://)[^\s/@]+:[^\s/@]+@', r'\1[REDACTED]@', s)
    return re.sub(
        r'(?i)((?:--)?[\w-]*(?:password|passwd|token|secret|api[_-]?key|authorization)[\w-]*(?:=|\s+))[^\s;]+',
        r'\1[REDACTED]',
        s,
    )[:1800]


def inspect_devices():
    def one(device):
        p = subprocess.run(
            ['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
            capture_output=True, text=True, timeout=7,
        )
        pids = list(map(int, re.findall(r'Process id\s*:\s*(\d+)', p.stdout)))
        recognized = re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', p.stdout)
        state = 'indeterminate' if p.returncode else ('busy' if pids else 'idle' if recognized else 'indeterminate')
        return dict(device=device, state=state, pids=pids, exit_code=p.returncode)

    with ThreadPoolExecutor(max_workers=8) as pool:
        devices = list(pool.map(one, range(8)))
    counts = {s: sum(d['state'] == s for d in devices) for s in ('idle', 'busy', 'indeterminate')}
    now = datetime.now(timezone.utc).isoformat()
    result = dict(observed_at_utc=now, devices=devices, counts=counts, all_idle=counts['idle'] == 8)
    if 0 < counts['busy'] < 8:
        details = []
        for pid in sorted({p for d in devices for p in d['pids']}):
            try:
                proc = Path('/proc') / str(pid)
                status = (proc / 'status').read_text()
                parent = int(re.search(r'^PPid:\s*(\d+)', status, re.M)[1])
                cmd = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                parent_cmd = (Path('/proc') / str(parent) / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                details.append(dict(pid=pid, ppid=parent, command=safe(cmd), parent_command=safe(parent_cmd),
                                    cwd=str((proc / 'cwd').resolve())))
            except (OSError, TypeError) as exc:
                details.append(dict(pid=pid, error=type(exc).__name__))
        HOST_TASK.mkdir(parents=True, exist_ok=True)
        path = HOST_TASK / ('partial-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
        path.write_text(json.dumps(dict(observed_at_utc=now, devices=devices, ownership=details), indent=2))
        result['ownership_evidence'] = str(path)
        result['occupant_sources'] = ['unknown' for _ in details]
    return result


if __name__ == '__main__':
    print(json.dumps(inspect_devices()))
