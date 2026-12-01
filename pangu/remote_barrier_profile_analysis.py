"""Measure saved baseline barrier scopes, following kernels and profiler step durations on CPU."""
import collections
from decimal import Decimal
import gc
import json
import pathlib
import re

capture = pathlib.Path.home() / 'work/pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04/model-profile-20261129-165456'
baseline = capture / 'barrier'
result = json.loads((baseline / 'result.json').read_text())
assert result['status'] == 'PASS' and result['exit_code'] == 0
files = sorted((baseline / 'profiler').rglob('trace_view.json'))
assert len(files) == 8
kernel_types = {'KERNEL_AIVEC', 'KERNEL_AICORE', 'KERNEL_MIX_AIC', 'KERNEL_MIX_AIV'}


def start(event):
    return Decimal(str(event['ts']))


def finish(event):
    return start(event) + Decimal(str(event.get('dur', 0)))


def compact(event):
    return {'name': event['name'], 'start_us': str(start(event)),
            'duration_us': str(Decimal(str(event.get('dur', 0)))),
            'end_us': str(finish(event)), 'tid': event.get('tid')}


def extrema(values):
    values = [(rank, Decimal(str(value))) for rank, value in values]
    low = min(values, key=lambda item: item[1])
    high = max(values, key=lambda item: item[1])
    return {'min_us': str(low[1]), 'max_us': str(high[1]),
            'spread_us': str(high[1] - low[1]), 'min_rank': low[0], 'max_rank': high[0]}


rank_data = []
for path in files:
    before = path.stat()
    rank = int(re.search(r'/rank_(\d+)_', path.as_posix()).group(1))
    payload = json.loads(path.read_text(), parse_float=Decimal)
    events = payload['traceEvents'] if isinstance(payload, dict) else payload
    spans = [event for event in events if event.get('ph') == 'X' and 'ts' in event]
    scopes = sorted([event for event in spans
                     if str(event.get('name', '')).startswith('alignment/interval/')], key=start)
    assert len(scopes) == 2
    kernels = sorted([event for event in spans
                      if event.get('args', {}).get('Task Type') in kernel_types], key=start)
    steps = sorted([event for event in spans
                    if str(event.get('name', '')).lower().startswith('profilerstep')], key=start)
    boundary_rows = []
    for scope in scopes:
        barriers = [event for event in spans
                    if str(event.get('name', '')).startswith('alignment/barrier/')
                    and start(scope) <= start(event) and finish(event) <= finish(scope)]
        assert sorted(event['name'] for event in barriers) == ['alignment/barrier/start', 'alignment/barrier/stop']
        subsequent = [event for event in kernels if start(event) >= finish(scope)]
        assert subsequent
        first = subsequent[0]
        following = [event for event in subsequent if event['tid'] == first['tid']][:8]
        containing = [step['name'] for step in steps
                      if start(step) <= start(scope) and finish(scope) <= finish(step)]
        boundary_rows.append({'step': int(scope['name'].rsplit('_', 1)[1]),
            'interval': compact(scope), 'barriers': [compact(event) for event in barriers],
            'first_model_kernel': compact(first), 'following_kernels': [compact(event) for event in following],
            'host_return_to_first_kernel_us': str(start(first) - finish(scope)),
            'containing_profiler_steps': containing})
    step_rows = []
    for step in steps:
        within = [event for event in kernels if start(step) <= start(event) < finish(step)]
        step_rows.append({**compact(step),
            'interval_boundary_steps': [int(scope['name'].rsplit('_', 1)[1]) for scope in scopes
                if start(step) <= start(scope) and finish(scope) <= finish(step)],
            'kernel_starts_in_host_window': len(within),
            'first_kernel_in_host_window': compact(within[0]) if within else None,
            'last_kernel_end_in_host_window_us': str(max(map(finish, within))) if within else None})
    first, second = boundary_rows
    gaps = {'from_boundary_step': first['step'], 'to_boundary_step': second['step'],
        'interval_entry_to_entry_us': str(Decimal(second['interval']['start_us']) - Decimal(first['interval']['start_us'])),
        'interval_return_to_return_us': str(Decimal(second['interval']['end_us']) - Decimal(first['interval']['end_us'])),
        'first_model_kernel_to_first_model_kernel_us': str(Decimal(second['first_model_kernel']['start_us']) - Decimal(first['first_model_kernel']['start_us'])),
        'previous_return_to_next_entry_us': str(Decimal(second['interval']['start_us']) - Decimal(first['interval']['end_us']))}
    rank_data.append({'rank': rank, 'boundaries': boundary_rows, 'profiler_steps': step_rows,
                      'between_boundaries': gaps})
    after = path.stat()
    assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
    del payload, events, spans, kernels, scopes, steps
    gc.collect()
assert sorted(item['rank'] for item in rank_data) == list(range(8))
rank_data.sort(key=lambda item: item['rank'])
boundary_summaries = []
for step in (2, 3):
    rows = [(item['rank'], next(row for row in item['boundaries'] if row['step'] == step)) for item in rank_data]
    summary = {'step': step, 'rank_count': len(rows),
        'interval_entry': extrema([(rank, row['interval']['start_us']) for rank, row in rows]),
        'interval_return': extrema([(rank, row['interval']['end_us']) for rank, row in rows]),
        'interval_duration': extrema([(rank, row['interval']['duration_us']) for rank, row in rows]),
        'first_model_kernel_start': extrema([(rank, row['first_model_kernel']['start_us']) for rank, row in rows]),
        'host_return_to_first_kernel': extrema([(rank, row['host_return_to_first_kernel_us']) for rank, row in rows]),
        'first_model_kernel_names': sorted({row['first_model_kernel']['name'] for _, row in rows})}
    for phase in ('stop', 'start'):
        items = [(rank, next(event for event in row['barriers'] if event['name'] == 'alignment/barrier/' + phase))
                 for rank, row in rows]
        summary['barrier_' + phase] = {field: extrema([(rank, event[field + '_us']) for rank, event in items])
                                     for field in ('start', 'end', 'duration')}
    boundary_summaries.append(summary)
step_summaries = []
for name in sorted({step['name'] for item in rank_data for step in item['profiler_steps']}):
    rows = [(item['rank'], step) for item in rank_data for step in item['profiler_steps'] if step['name'] == name]
    step_summaries.append({'name': name, 'rank_count': len(rows),
        'start': extrema([(rank, step['start_us']) for rank, step in rows]),
        'end': extrema([(rank, step['end_us']) for rank, step in rows]),
        'duration': extrema([(rank, step['duration_us']) for rank, step in rows]),
        'interval_boundary_steps': sorted({boundary for _, step in rows for boundary in step['interval_boundary_steps']})})
log_iterations = []
log_lines = (baseline / 'supervisor.log').read_text(errors='replace').splitlines()
log_interval = next((int(match.group(1)) for line in log_lines
    if (match := re.search(r'^\s*log_interval\s+\.{2,}\s+(\d+)\s*$', line))), None)
for line in log_lines:
    iteration = re.search(r'\biteration\s+(\d+)\s*/\s*(\d+)\s*\|', line)
    if not iteration:
        continue
    elapsed = re.search(r'elapsed time per iteration\s*\((ms|s)\)\s*:\s*([+\-\d.Ee]+)', line, re.I)
    item = {'iteration': int(iteration.group(1)), 'total_iterations': int(iteration.group(2)),
            'elapsed_time_per_iteration_ms': float(Decimal(elapsed.group(2)) * (1000 if elapsed.group(1).lower() == 's' else 1)) if elapsed else None}
    log_iterations.append(item)
summary = {'schema': 'pangu_barrier_profile_analysis.v1', 'read_only': True,
    'capture_date': '2026-11-29', 'source_commit': result['source_commit'],
    'capture_root': str(baseline), 'context': result['context'],
    'measurement': 'CANN profiler timestamps; cross-rank max-minus-min without per-rank normalization; includes profiler conversion uncertainty',
    'boundaries': boundary_summaries, 'profiler_steps': step_summaries,
    'log_iterations': log_iterations, 'log_interval': log_interval,
    'between_boundaries': {key: extrema([(item['rank'], item['between_boundaries'][key]) for item in rank_data])
        for key in rank_data[0]['between_boundaries'] if key.endswith('_us')},
    'rank_data': rank_data, 'saved_profiles_unchanged': True, 'device_work_launched': False}
destination = capture / 'barrier_baseline_analysis_v1'
destination.mkdir(exist_ok=True)
(destination / 'analysis.json').write_text(json.dumps(summary, indent=2))
encoded = json.dumps(summary)
assert len(encoded.encode()) < 62000, 'Detailed report retained; use a smaller read-only export'
print(encoded)
