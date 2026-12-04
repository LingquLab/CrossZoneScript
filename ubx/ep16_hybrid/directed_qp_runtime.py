"""Inspect recent runtime errors belonging to the failed EP16 BS128 attempt."""
import argparse
import json
from pathlib import Path
import re

from run import ssh

PAYLOAD = r"""
from collections import Counter
import json
from pathlib import Path
import re
import sys

case = Path(sys.argv[1])
controller = case.parent / (case.name + '-controller.log')
if not controller.is_file():
    print(json.dumps(dict(controller=False)))
    raise SystemExit(0)
logs = list(case.glob('rank*/worker.log'))
log_text = '\n'.join(log.read_text(errors='replace') for log in logs)
controller_text = controller.read_text(errors='replace')
windows = [path.stat().st_mtime for path in logs + [controller]]
first, last = min(windows) - 220, max(windows) + 20
candidates = []
for directory in (Path('/root/ascend/log/debug/plog'), Path('/var/log/npu/slog/debug/plog')):
    for path in directory.glob('*.log'):
        changed = path.stat().st_mtime
        if first <= changed <= last:
            candidates.append((changed, path))
conditions = re.compile(r'507046|507033|aiv.{0,45}timeout|aicore.{0,45}timeout|task.{0,32}timeout|'
                        r'error code.{0,30}(0x|507)|exception reason|fault type|MTE.{0,22}(error|exception)', re.I)
samples, counts = [], Counter()
scanned = 0
for _, path in sorted(candidates, reverse=True)[:64]:
    with path.open('rb') as stream:
        head = stream.read(96000)
        stream.seek(max(0, path.stat().st_size - 512000))
        tail = stream.read(512000)
    body = (head + tail).decode(errors='replace')
    if 'ubx_dispatch_hardware_ep16' not in body:
        continue
    scanned += 1
    for line in body.splitlines():
        if (match := conditions.search(line)):
            counts[match.group().lower()[:80]] += 1
            if len(samples) < 8:
                begin = max(0, match.start()-24)
                end = min(len(line), match.end()+150)
                samples.append(re.sub(r'[\x00-\x1f\x7f]', ' ', line[begin:end]))
markers = re.findall(r'(?m)^.*(clock warmup completion: [0-9]+|set device: [0-9]+|'
                     r'EP16 QP allocation failed at default depth|open EP16 NDA provider: -?[0-9]+)',log_text)
print(json.dumps(dict(controller=True, worker_codes=dict(Counter(markers)), candidate_logs=len(candidates),
    worker_logs=scanned, runtime_counts=dict(counts.most_common(10)), runtime_examples=samples,
    controller_errors=[x.strip()[:190] for x in controller_text.splitlines()
                       if 'Error:' in x][-2:]),separators=(',',':')))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text())
    assert re.fullmatch('[a-f0-9]{40}', args['revision'])
    assert type(args['attempt']) is int and 1 <= args['attempt'] <= 99
    path = (f'/root/ubx-ep16-hybrid-{args["revision"][:12]}'
            f'/bs128-full-rdma25-{args["attempt"]}')
    result = ssh(['python3', '-', path], 'directed-qp-runtime.log', timeout=50, data=PAYLOAD.encode())
    print(json.dumps(dict(ssh_exit=result.returncode,
                          evidence=json.loads(result.stdout) if not result.returncode else None),
                     separators=(',',':')))


if __name__ == '__main__':
    main()
