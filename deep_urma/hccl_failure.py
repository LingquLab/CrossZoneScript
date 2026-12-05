#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""通过 Bridge 读取两个容器中本次失败进程的 HCCL 日志。"""
import json
import logging
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'urma48'))
from deploy_run import connect_recovery, remote
from build_via_bridge import CONTAINER, REVISION


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8' / 'urma-bench' / 'ssh-deps'))
    inside = Path(__file__).with_name('hccl_failure_node.py').read_text()
    code = '''import json, subprocess
p = subprocess.run(['docker', 'exec', 'deepep_test', 'python3', '-c', INSIDE, ROOT],
                   capture_output=True, timeout=90)
report = {'container_probe_exit': p.returncode, 'stderr_bytes': len(p.stderr)}
if p.returncode == 0 and not p.stderr:
    report['evidence'] = json.loads(p.stdout)
print(json.dumps(report))
'''.replace('INSIDE', repr(inside)).replace('ROOT', repr(CONTAINER))
    rows = []
    for node in (0, 1):
        row = {'node': node}
        try:
            with connect_recovery(node, []) as client:
                row.update(remote(client, code, 110))
        except Exception as exc:
            row['collection_error'] = type(exc).__name__
        rows.append(row)
    root = Path.cwd() / 'deep-urma-functional' / REVISION
    (root / 'hccl-failure-evidence.json').write_text(json.dumps(rows, indent=2))
    print(json.dumps({'revision': REVISION, 'nodes': rows}), flush=True)
    return 0 if all(row.get('container_probe_exit') == 0 and not row.get('stderr_bytes') for row in rows) else 2


if __name__ == '__main__':
    raise SystemExit(main())
