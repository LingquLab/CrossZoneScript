"""Read build, run and trace-save state for the requested EP16 candidate."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from run import ssh
from run_and_save import DEST

REMOTE = r"""
from collections import Counter
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
attempt = int(sys.argv[2])
selection = sys.argv[3]
profile_mode = sys.argv[4]
sizes = [int(bs) for bs in sys.argv[5:]]

def read(path):
    return path.read_text(errors='replace') if path.is_file() else ''

build_status = read(root/'build-status.txt').strip()
build_log = read(root/'build.log')
patterns = r': (?:fatal )?error:|UBX_HAVE_NDA is disabled|CMake Error|AssertionError|Could NOT find'
diagnostics = [line.strip().replace(str(root), '<run>')[:250]
               for line in build_log.splitlines() if re.search(patterns, line)]
rows = []
for bs in sizes:
    name = f'bs{bs}-{profile_mode}-rdma{selection}-{attempt}'
    case = root/name
    logs = list(case.glob('rank*/worker.log'))
    codes = Counter()
    examples = []
    for log in logs:
        for line in read(log).splitlines():
            for marker in (r'open EP16 NDA provider: -?[0-9]+',
                           r'create EP16 directed QPs: -?[0-9]+',
                           r'connect EP16 directed QPs: -?[0-9]+',
                           r'register EP16 RDMA memory: -?[0-9]+',
                           r'export EP16 RDMA views or validate queue capacity: -?[0-9]+',
                           r'RDMA AIV create_(?:qp|cq)_extend failed',
                           r'EP16 QP allocation failed at default depth',
                           r'clock warmup completion: [0-9]+',
                           r'set device: [0-9]+',
                           r'dispatch completion: [0-9]+'):
                if (match := re.search(marker, line)):
                    codes[match.group()]+=1
                    if 'RDMA AIV create_' in line and len(examples)<4:
                        examples.append(line.split('RDMA AIV ',1)[1][:230])
    controller = [line.strip().replace(str(root), '<run>')[:235]
                  for line in read(root/(name+'-controller.log')).splitlines()
                  if re.search(r'Error:|AssertionError$', line)]
    perf = {}
    if (case/'summary.json').is_file():
        result = json.loads(read(case/'summary.json'))
        if (result.get('bs') == bs and result.get('profile_mode') == profile_mode
                and (result.get('rdma_mode') == 'bound-peer' if selection == 'bound-peer'
                     else result.get('rdma_two_hop_percent') == float(selection))
                and result.get('passed') and result.get('clock_aligned')
                and result.get('round_end_barrier') and result.get('warmup') == 10
                and result.get('measured') == 50):
            perf = {key: round(result[key], 3) for key in (
                'rank_mean_us', 'round_rank_max_mean_us', 'round_rank_max_p95_us',
                'max_rank_start_skew_us')}
            perf.update(route_sha256=result['route_sha256'], passed=True)
    progress=case/'warmup-progress.json'
    rows.append(dict(bs=bs, warmup_progress=json.loads(read(progress)) if progress.is_file() else None,
                     performance=perf, case=case.is_dir(), workers=len(logs),
                     clocks=len(list(case.glob('clock-calibration/*.model'))),
                     summary=(case/'summary.json').is_file(),
                     trace=(case/'dispatch.last.trace.json').is_file(),
                     codes=dict(codes), diagnostics=examples, controller=controller[-3:]))
print(json.dumps(dict(build=build_status, build_errors=diagnostics[:8], rows=rows),
                 separators=(',',':')))
"""


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('--args-file', type=Path, required=True)
    args = json.loads(cli.parse_args().args_file.read_text(encoding='utf-8'))
    revision = args['revision']
    attempt = args['attempt']
    assert re.fullmatch('[a-f0-9]{40}', revision)
    assert type(attempt) is int and 1 <= attempt <= 99
    percent = args.get('percent', 25)
    assert type(percent) in (int, float) and 0 <= percent <= 50 and (2 * float(percent)).is_integer()
    selection = args.get('mode', str(percent))
    assert selection in (str(percent), 'bound-peer')
    default_sizes = (64, 128) if selection == 'bound-peer' else (128, 256)
    sizes = args.get('sizes', default_sizes)
    assert sizes and all(type(bs) is int and bs in (32, 64, 128, 256, 512) for bs in sizes)
    root = '/root/ubx-ep16-hybrid-' + revision[:12]
    profile_mode = args.get('profile_mode', 'full')
    assert profile_mode in ('full', 'core-total')
    folder = DEST / revision[:7]
    if profile_mode == 'core-total':
        root += '-core-total'
        folder /= profile_mode
    result = ssh(['python3', '-', root, str(attempt), selection, profile_mode, *map(str, sizes)], 'directed-qp-status.log',
                 timeout=45, data=REMOTE.encode())
    if args.get('archive_attempt', False):
        folder /= f'attempt-{attempt}'
    receipt = folder / f'rdma{selection}-attempt-{attempt}.json'
    local_rows = []
    if receipt.is_file():
        local_rows = [row for row in json.loads(receipt.read_text(encoding='utf-8'))['results'] if row['bs'] in sizes]
    traces = {str(bs): (folder / f'bs{bs}-rdma{selection}.last.trace.json').is_file() for bs in sizes}
    print(json.dumps(dict(ssh_exit=result.returncode,
                          remote=json.loads(result.stdout) if result.returncode == 0 else None,
                          local_rows=local_rows, local_traces=traces), separators=(',',':')))


if __name__ == '__main__':
    main()
