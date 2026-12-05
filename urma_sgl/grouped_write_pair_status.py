"""统计双 hidden 测试已在全部节点完成的用例。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path

import grouped_write_pair as pair
from deploy import password, remote_run


STATUS = r'''
import json
from pathlib import Path
import sys
job, index, *sizes = sys.argv[1:]
result = {}
for hidden in sizes:
    rows = {}
    for path in (Path(job) / ('write-hidden-' + hidden)).glob('*/node' + index + '.json'):
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if row.get('passed') in (True, False):
            rows[path.parent.name] = row['passed']
    result[hidden] = rows
print(json.dumps(result))
'''


def read_node(client, index):
    rc, out, _ = remote_run(client, ['timeout', '12', 'python3', '-c', STATUS, pair.JOB,
                                     str(index), *map(str, pair.HIDDEN_SIZES)], 16)
    return {'error': rc} if rc else {'rows': json.loads(out)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    hosts = args['hosts']
    assert len(hosts) == len(set(hosts)) == 8
    for name in ('paramiko', 'paramiko.transport'):
        logging.getLogger(name).disabled = True
    secret = password()
    runner = pair.base.runner
    with ThreadPoolExecutor(max_workers=8) as pool:
        reports = list(pool.map(lambda item: runner.execute(item[1], secret, read_node, item[0]), enumerate(hosts)))
    summary = {}
    for hidden in map(str, pair.HIDDEN_SIZES):
        rows = [r['rows'][hidden] for r in reports if 'rows' in r]
        common = set.intersection(*(set(row) for row in rows)) if len(rows) == 8 else set()
        summary[hidden] = {'completed': len(common) if len(rows) == 8 else None,
                           'passed': sum(all(row[key] for row in rows) for key in common) if len(rows) == 8 else None,
                           'node_counts': [len(r['rows'][hidden]) if 'rows' in r else None for r in reports]}
    print(json.dumps(summary, separators=(',', ':')))


if __name__ == '__main__':
    main()
