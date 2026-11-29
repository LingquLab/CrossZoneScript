"""Read preserved diagnosis evidence in small pages; never connect to an NPU."""
import argparse
import collections
import json
import pathlib

from ep32_compact_outbox import decode


ARCHIVES = {
    'e19d8ab289bd6876b7085f772e8c1c8cd1517488e82ab1da10f1fbb6fb3fe928.txt':
        'ep32-dispatch-queue-diagnosis',
    '03eba86acb13a06032fc6b86fd67aa6f8200897d0c9df92c069e487ea4255e7d.txt':
        'ep32-deploy-key-queue-diagnosis',
}


def select(evidence, host_index, section, index=0):
    host = evidence['hosts'][host_index]
    data = host['evidence']
    if section == 'queues':
        rows = data.get('queue_snapshots', [])
        histogram = collections.Counter()
        first = None
        for row in rows:
            for state, count in row.get('queue_status_histogram', []):
                histogram[tuple(state)] += count
            if first is None and row.get('failing_queues'):
                q = row['failing_queues'][0]
                first = {'rank': row['rank'], 'aiv': q.get('aiv'),
                         'copy': q.get('state_copy_error'), 'error': q.get('error'),
                         'syndrome': q.get('syndrome'), 'producer': q.get('producer'),
                         'completed': q.get('completed'), 'cq': q.get('cq_consumer')}
        return {'host': host['host'], 'snapshots': len(rows),
                'hist': [[list(k), v] for k, v in histogram.most_common(3)],
                'first_bad': first}
    assert section == 'plog'
    lines = [(pathlib.Path(log['file']).name, line)
             for log in data.get('plog', []) for line in log.get('diagnostics', [])]
    if index >= len(lines):
        return {'host': host['host'], 'diagnostics': len(lines)}
    name, line = lines[index]
    # Keep the diagnostic suffix, where CANN reports the concrete device error.
    return {'host': host['host'], 'diagnostics': len(lines), 'index': index,
            'file': name, 'text': line[-230:]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
    archives = pathlib.Path('outbox-originals')
    archive = next(name for name in ARCHIVES if (archives / name).is_file())
    original = decode((archives / archive).read_text())
    assert original['task_id'] == ARCHIVES[archive]
    summary = original['summary']
    evidence = json.loads(summary[summary.index('{'):])
    result = select(evidence, args.get('host', 0), args.get('section', 'queues'),
                    args.get('index', 0))
    output = json.dumps(result, separators=(',', ':'), ensure_ascii=True)
    assert len(output.encode()) <= 400, 'Evidence page needs a narrower selection'
    print(output)
