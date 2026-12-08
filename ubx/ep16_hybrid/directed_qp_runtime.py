"""Read bounded runtime errors for a saved EP16 attempt and locate retained HCCL records."""
import argparse
import json
from pathlib import Path
import re

from run import DEPS, ssh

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
record_candidates=[]
for base in (Path('/root'),Path(sys.argv[2])):
    entries=[]
    for pattern in ('*hccl*','*HCCL*','*qualification*'):
        entries.extend(base.glob(pattern))
    for entry in sorted(set(entries))[:24]:
        files=[entry] if entry.is_file() else sorted(entry.glob('*.log'))+sorted(entry.glob('*.json'))+sorted(entry.glob('*.md'))+sorted(entry.glob('*.txt'))
        for path in files[:6]:
            if not path.is_file() or len(record_candidates)>=12:
                continue
            with path.open('rb') as stream:
                head=stream.read(4000)
                stream.seek(max(0,path.stat().st_size-12000))
                tail=stream.read(12000)
            chosen=[line.strip()[-220:] for line in (head+tail).decode(errors='replace').splitlines()
                    if re.search(r'HCCL|hccl|CANN|driver|firmware|90\.90\.93\.188|PASSED|PASS|rank|device',line)]
            record_candidates.append(dict(path=str(path),bytes=path.stat().st_size,excerpts=chosen[-4:]))
print(json.dumps(dict(controller=True, qualification_record_candidates=record_candidates, worker_codes=dict(Counter(markers)), candidate_logs=len(candidates),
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
    bs,percent,mode=args.get('bs',128),args.get('percent',25),args.get('profile_mode','full')
    assert type(bs) is int and bs in (32,64,128,256,512)
    assert type(percent) in (int,float) and 0<=percent<=50
    assert mode in ('full','core-total')
    path = (f'/root/ubx-ep16-hybrid-{args["revision"][:12]}' + ('-core-total' if mode=='core-total' else '')
            + f'/bs{bs}-{mode}-rdma{percent}-{args["attempt"]}')
    result = ssh(['python3', '-', path, DEPS], 'directed-qp-runtime.log', timeout=60, data=PAYLOAD.encode())
    assert result.returncode==0, 'saved runtime evidence SSH failed'
    print(json.dumps(dict(revision=args['revision'],bs=bs,percent=percent,profile_mode=mode,attempt=args['attempt'],ssh_exit=result.returncode,
                          evidence=json.loads(result.stdout) if not result.returncode else None),
                     separators=(',',':')))


if __name__ == '__main__':
    main()
