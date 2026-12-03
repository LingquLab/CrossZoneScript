"""查找 HCCL 实际结果记录及官方设备选择参数；不把脚本当作通过证据。"""

import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def main(args):
    result = {'status': 'PASS', 'read_only': True, 'qualification_records': []}
    deadline = time.monotonic() + 45
    excluded = {'.git', '3rdparty', 'node_modules', 'source', 'runtime-source', 'clock-source',
                'include', 'src', 'reference', 'miniconda3', '.cache', 'op-simulator', 'tilelang'}
    for base in [Path('/home/c00996840/ai'), Path('/root')]:
        for directory, children, files in os.walk(base):
            children[:] = [child for child in children if child not in excluded]
            depth = len(Path(directory).relative_to(base).parts)
            if depth >= 7:
                children[:] = []
            if time.monotonic() > deadline:
                result['record_search_time_limited'] = True
                break
            for filename in files:
                path = Path(directory) / filename
                if path.suffix not in {'.log', '.json', '.txt', '.md'}:
                    continue
                if not re.search(r'hccl|baseline|qualification', str(path), re.IGNORECASE):
                    continue
                if path.stat().st_size > 2 * 1024 * 1024:
                    continue
                text = path.read_text(errors='replace')
                if not re.search(r'hccl|all_reduce_test|aiv_only', text, re.IGNORECASE):
                    continue
                selected = [line[:350] for line in text.splitlines() if re.search(
                    r'ASCEND_RT_VISIBLE_DEVICES|aiv_only|all_reduce_test|devices|success|failed|\b14\b|\b15\b', line, re.IGNORECASE)]
                result['qualification_records'].append({'path': str(path), 'mtime': path.stat().st_mtime,
                                                        'evidence': selected[:5]})
                if len(result['qualification_records']) >= 18:
                    break
            if len(result['qualification_records']) >= 18:
                break
        if len(result['qualification_records']) >= 18:
            break
    probe = r'''set -u
source /usr/local/Ascend/cann/set_env.sh >/dev/null
printf '\n=== official HCCL help (no workload) ===\n'
timeout 10 /usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/all_reduce_test -h 2>&1
printf '\n=== MPI tools ===\n'
command -v mpirun || true
find /usr/local /opt /root -maxdepth 5 -type f -name mpirun -print 2>/dev/null | head -10
printf '\n=== HCCL installed device-selection instructions ===\n'
find /usr/local/Ascend/cann-9.2.T101/tools/hccl_test -maxdepth 2 -type f \( -iname '*readme*' -o -iname '*.md' \) -print 2>/dev/null | while read -r file; do
  grep -n -E 'VISIBLE_DEVICES|aiv_only|device.*list|device.*id|start.*device|\-p |\-r ' "$file" | head -18
done
printf '\n=== current requested occupancy ===\n'
for device in 7 11 14 15; do timeout 8 npu-smi info -t proc-mem -i "$device"; done
'''
    command = subprocess.run(['bash', '-s'], input=probe.encode(), capture_output=True, timeout=50)
    result['prerequisite_evidence'] = command.stdout.decode(errors='replace')[:18000]
    print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)


if __name__ == '__main__':
    main(json.loads(base64.urlsafe_b64decode(sys.argv[1])))
