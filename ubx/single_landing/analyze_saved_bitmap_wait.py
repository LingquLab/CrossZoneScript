"""Inspect saved BS32 bitmap windows and paired publishers; never launch workloads."""
import argparse
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re
import statistics

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
candidate = cfg['candidate']
assert re.fullmatch('[0-9a-f]{40}', candidate)
namespace = Path('ep32-planning-' + candidate[:7])
state = json.loads((namespace / 'matrix-state.json').read_text(encoding='utf-8'))
assert state['status'] in ('CANCELLED', 'EXITED', 'FAILED')
cases = [c for c in state['cases'] if c['revision'] == candidate and c['bs'] == 32
         and c['profile_mode'] == 'full']
assert len(cases) == 1
collection = Path(cases[0]['collection'])


def corrected(models, cycle):
    with localcontext() as context:
        context.prec = 40
        value = Decimal(cycle)
        for name in ('local', 'bridge'):
            model = models[name]
            value += Decimal(str(model['offset'])) + Decimal(str(model['rate'])) * (
                value - Decimal(model['anchor']))
        return value


snapshots = {}
names = ('relay_bitmap_wait', 'relay_bitmap_publish', 'route_peer_flag_wait',
         'route_remote_load', 'route_send_to_doorbell', 'planning')
for rank in range(32):
    directory = collection / ('host' + str(rank // 16)) / ('rank' + str(rank))
    records = json.loads((directory / 'core-total-records.json').read_text(encoding='utf-8'))
    last = records[-1]
    assert last['round'] == 59
    models = json.loads((directory / 'clock-models.json').read_text(encoding='utf-8'))
    trace = json.loads((directory / 'dispatch.last.trace.json').read_text(encoding='utf-8'))
    assert trace['metadata']['revision'] == candidate and trace['metadata']['round'] == 59
    origin = min(core['start'] for core in last['cores'])
    events = {}
    for event in trace['traceEvents']:
        if event.get('ph') != 'X' or event.get('name') not in names:
            continue
        key = (event['tid'], event['name'])
        begin = origin + round(event['ts'] * 1000)
        end = origin + round((event['ts'] + event['dur']) * 1000)
        events.setdefault(key, []).append((corrected(models, begin), corrected(models, end)))
    for core in range(24):
        for name in ('relay_bitmap_wait', 'relay_bitmap_publish'):
            events[core, name].sort()
            assert len(events[core, name]) == (2 if core < 8 else 1)
    snapshots[rank] = dict(origin=corrected(models, origin), events=events)

reference = snapshots[0]['origin']


def micros(value):
    return round(float(value / Decimal(1000)), 3)


rows = []
for rank in range(32):
    for core in range(24):
        for phase in ('local', 'remote') if core < 8 else ('remote',):
            index = 0 if phase == 'local' or core >= 8 else 1
            begin, end = snapshots[rank]['events'][core, 'relay_bitmap_wait'][index]
            pub_begin, pub_end = snapshots[rank ^ 2]['events'][core, 'relay_bitmap_publish'][index]
            rows.append(dict(rank=rank, core=core, phase=phase,
                             wait_start_us=micros(begin - reference), wait_end_us=micros(end - reference),
                             wait_duration_us=micros(end - begin),
                             peer_publish_start_us=micros(pub_begin - reference),
                             peer_publish_end_us=micros(pub_end - reference),
                             peer_publish_after_wait_start_us=micros(pub_end - begin),
                             wait_end_after_peer_publish_us=micros(end - pub_end)))


def summarize(selected):
    result = dict(samples=len(selected))
    for field in ('wait_start_us', 'wait_end_us', 'wait_duration_us',
                  'peer_publish_after_wait_start_us', 'wait_end_after_peer_publish_us'):
        values = [row[field] for row in selected]
        result[field] = dict(min=round(min(values), 3), median=round(statistics.median(values), 3),
                             mean=round(statistics.mean(values), 3), max=round(max(values), 3))
    return result


groups = {}
for phase, group, cores in (('local', 'first8_local', range(8)),
                            ('remote', 'first8_remote', range(8)),
                            ('remote', 'other16_remote', range(8, 24))):
    groups[group] = summarize([r for r in rows if r['phase'] == phase and r['core'] in cores])
result = dict(revision=candidate, bs=32, round=59, new_tests_run=False,
              reference='frozen clock models; time relative to rank0 first core entry', groups=groups, rows=rows,
              caveat='peer publication is command submission, not remote visibility; wait includes polling and bitmap load')
(namespace / 'saved-bitmap-wait-analysis.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
rank0 = [[r['core'], r['phase'], r['wait_start_us'], r['wait_end_us'], r['wait_duration_us'],
          r['peer_publish_end_us']] for r in rows if r['rank'] == 0]
output = json.dumps(dict(revision=candidate, bs=32, round=59, new_tests_run=False,
                         groups=groups, rank0_columns=['core', 'phase', 'wait_start_us', 'wait_end_us',
                                                       'wait_duration_us', 'peer_publish_end_us'],
                         rank0=rank0, caveat=result['caveat']), separators=(',', ':'))
if cfg.get('route_details', False):
    def windows(rank, core, name):
        return [[micros(begin-reference), micros(end-reference), micros(end-begin)]
                for begin, end in snapshots[rank]['events'].get((core, name), [])]

    consumers = [dict(rank=rank, source_rank=rank+16, route_holder_rank=0, core=core,
                      windows={name: windows(rank, core, name) for name in
                               ('route_peer_flag_wait', 'route_remote_load', 'planning',
                                'relay_bitmap_publish', 'relay_bitmap_wait')})
                 for rank in (0, 2) for core in (8, 12, 20)]
    senders = [dict(rank=rank, core=20, destination_route_holder_rank=0,
                    windows=windows(rank, 20, 'route_send_to_doorbell')) for rank in (16, 18)]
    route_result = dict(revision=candidate, bs=32, round=59, new_tests_run=False,
                        reference='frozen clock models; time relative to rank0 first core entry',
                        window_columns=['start_us', 'end_us', 'duration_us'],
                        consumers=consumers, senders=senders,
                        caveat='route flag wait end is software observation, not NIC arrival; sender window ends at submission')
    (namespace / 'saved-route-bitmap-chain.json').write_text(json.dumps(route_result, indent=2), encoding='utf-8')
    output = json.dumps(route_result, separators=(',', ':'))
assert len(output.encode('utf-8')) < 6500
print(output)
