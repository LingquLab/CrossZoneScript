"""Measure EP16 sender phases before the first doorbell from saved traces."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import statistics

from run_and_save import DEST

PHASES = (
    ('planning', 60, 13),
    ('plan_end_to_restore', 13, 1232),
    ('restore', 1232, 1233),
    ('restore_to_submit', 1233, 34),
    ('submit_setup', 34, 105),
    ('encode', 105, 106),
    ('sq_publish', 106, 107),
    ('publish_to_ring', 107, 108),
    ('ring', 108, 109),
    ('plan_start_to_doorbell', 60, 109),
    ('plan_end_to_doorbell', 13, 109),
)
EVENTS = {marker for _, first, last in PHASES for marker in (first, last)}


def measure(raw):
    per_core = defaultdict(dict)
    for event in json.loads(raw)['traceEvents']:
        if event['ph'] != 'i' or event['tid'] >= 24:
            continue
        marker = event['args']['event']
        if marker in EVENTS:
            per_core[event['pid'], event['tid']].setdefault(marker, event['ts'])
    assert len(per_core) == 384
    work = {core: row for core, row in per_core.items() if 109 in row}
    values = {
        core: [row[last] - row[first] for _, first, last in PHASES]
        for core, row in work.items()
    }
    assert values and all(min(amounts) >= 0 for amounts in values.values())
    slowest = max(values, key=lambda core: values[core][-1])
    means = [round(statistics.mean(column), 3) for column in zip(*values.values())]
    return dict(active=len(work), mean_us=means, slowest=list(slowest),
                slowest_us=[round(value, 3) for value in values[slowest]])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    results = []
    for revision, bs, percent, digest in args['cases']:
        assert re.fullmatch(r'[0-9a-f]{7}', revision)
        assert type(bs) is int and bs in (128, 256) and type(percent) is int and 0 <= percent <= 50
        raw = (DEST / revision / f'bs{bs}-rdma{percent}.last.trace.json').read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest
        results.append(dict(revision=revision, bs=bs, percent=percent, **measure(raw)))
    print(json.dumps(dict(phases=[phase[0] for phase in PHASES], results=results), separators=(',', ':')))


if __name__ == '__main__':
    main()
