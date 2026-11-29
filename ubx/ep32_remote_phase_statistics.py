"""Read existing events/verified rounds only; emit aggregate phase statistics."""
from collections import defaultdict
import json
import pathlib
import struct
import sys

index = int(sys.argv[1])
assert index in (0, 1)
variants = {
    'old': ('/root/deepep-ep32-6863d3b1017e', 'clock-full',
            '6863d3b1017e7870a10f69a937488ca13b5481fd'),
    'new': ('/root/deepep-rdma-b776d5d27f4f', 'rdma-clock-full',
            'b776d5d27f4fd394860e0aa2c8a238d2ae2b8fbe'),
}
pairs = {'plan': (12, 13), 'receive_plan': (12, 13),
         'qp_issue': (1230, 1231), 'qp_finish': (1232, 1233),
         'prepare': (32, 33), 'submit': (34, 35), 'wait': (38, 39),
         'retire': (111, 112), 'encode_setup': (1208, 1209), 'encode_drain': (1214, 1215),
         'before_encode': (34, 1208), 'publish': (1215, 35),
         'entry_to_submit_end': (1, 35), 'entry_to_wait_end': (1, 39),
         'entry_to_join': (1, 1000), 'after_wait_to_join': (39, 1000)}
needed = {point for pair in pairs.values() for point in pair}
result = {}
for label, (root, prefix, revision) in variants.items():
    result[label] = {}
    for bs in (32, 64, 128):
        path = pathlib.Path(root) / 'results' / (prefix+'-bs'+str(bs)+'-01-host'+str(index))
        host = json.loads((path / 'host-result.json').read_text())
        assert host['revision'] == revision and host['passed'] and host['clock_aligned']
        assert host['profile_mode'] == 'full' and host['measured'] == 30
        samples, routes = defaultdict(list), set()
        for rank in range(index*16, (index+1)*16):
            rankdir = path / ('rank'+str(rank))
            rows = [json.loads(line) for line in (rankdir / 'rounds.jsonl').read_text().splitlines()]
            assert len(rows) == 40
            with (rankdir / 'events.bin').open('rb') as events:
                for r, row in enumerate(rows):
                    assert row['round'] == r and row['revision'] == revision and row['verified']
                    assert row['flags_epoch_verified'] and row['profile_mode'] == 'full'
                    routes.add(row['route_sha256'])
                    if r < 10:
                        continue
                    scale = 1e6 / row['tick_hz']
                    assert [item['core'] for item in row['cores']] == list(range(56))
                    for item in row['cores'][:16]:
                        profile = item['profile']
                        assert profile['status'] == 0 and profile['dropped'] == 0
                        events.seek(item['event_offset'])
                        raw = events.read(profile['count']*16)
                        assert len(raw) == profile['count']*16
                        points = defaultdict(list)
                        for packed, tick in struct.iter_unpack('<QQ', raw):
                            event = packed & 65535
                            if event in needed:
                                assert profile['start'] <= tick <= profile['end']
                                points[event].append(tick)
                        for name, (begin, end) in pairs.items():
                            # Sender AIVs also receive local payloads after
                            # submitting RDMA. Both plans reuse events 12/13.
                            if name in ('plan', 'receive_plan'):
                                assert len(points[begin]) == len(points[end]) == 2, (r, item['core'], name)
                                which = int(name == 'receive_plan')
                                duration = (points[end][which]-points[begin][which])*scale
                            elif len(points[begin]) == len(points[end]) == 1:
                                duration = (points[end][0]-points[begin][0])*scale
                            else:
                                continue
                            assert duration >= 0, (r, item['core'], name, 'negative duration')
                            samples[name].append([r, duration])
        assert len(routes) == 1
        for name in ('plan', 'receive_plan', 'qp_issue', 'qp_finish', 'submit', 'entry_to_join'):
            assert len(samples[name]) == 16*16*30, name
        aggregates = {}
        for name, values in samples.items():
            rounds = defaultdict(list)
            for r, value in values:
                rounds[r].append(value)
            aggregates[name] = {r: {'n': len(group), 'sum': sum(group), 'max': max(group)}
                                for r, group in rounds.items()}
        result[label][str(bs)] = {'revision': revision, 'route_sha256': routes.pop(), 'phases': aggregates}
print(json.dumps(result, separators=(',', ':')))
