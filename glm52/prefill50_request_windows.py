"""Validate measured requests and align each batch using its bracketing clock samples."""
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path

SEEDS = tuple(range(1711, 1717)) + tuple(range(1718, 1762))
CLOCK_FILES = {
    'initial': ('clock-before.json', 'clock-after.json'),
    'resumed': ('clock-resume-before.json', 'clock-resume-after.json'),
}


def read_json(path):
    return json.loads(Path(path).read_text(), parse_float=Decimal)


def sample_time_ns(sample):
    return int(Decimal(str(sample['observed_unix'])) * 1000000000)


def interpolate_offset(client_time_ns, before, after):
    left, right = sample_time_ns(before), sample_time_ns(after)
    assert left < right and left <= client_time_ns <= right, 'Request is outside its clock bracket'
    first = int(before['best']['offset_ns'])
    last = int(after['best']['offset_ns'])
    assert before['best']['rtt_ns'] > 0 and after['best']['rtt_ns'] > 0
    fraction = Fraction(client_time_ns - left, right - left)
    return round(first + fraction * (last - first))


def request_windows(run, node):
    run = Path(run)
    assert node in (0, 1)
    request_paths = sorted((run / 'requests').glob('request-*.json'))
    expected = {f'request-{seed}.json' for seed in (1710, *SEEDS)}
    assert {path.name for path in request_paths} == expected, 'Unexpected measured request file set'
    warmup = read_json(run / 'requests/request-1710.json')
    assert warmup['phase'] == 'warmup' and warmup['seed'] == 1710
    clocks = {name: tuple(read_json(run / file) for file in files) for name, files in CLOCK_FILES.items()}
    result = []
    previous_end = None
    for iteration, seed in enumerate(SEEDS, start=1):
        row = read_json(run / 'requests' / f'request-{seed}.json')
        assert row['phase'] == 'measured' and row['seed'] == seed and row['iteration'] == iteration
        assert len(row['token_ids']) == 128
        assert (row['usage']['prompt_tokens'], row['usage']['completion_tokens']) == (8192, 128)
        lo, hi = int(row['wall_start_ns']), int(row['wall_end_ns'])
        assert lo < hi and (previous_end is None or previous_end <= lo), 'Request windows overlap'
        previous_end = hi
        batch = 'initial' if seed <= 1716 else 'resumed'
        before, after = clocks[batch]
        start_offset = interpolate_offset(lo, before, after)
        end_offset = interpolate_offset(hi, before, after)
        first_event = lo + round(Decimal(str(row['ttft_ms'])) * 1000000)
        assert lo < first_event < hi
        first_offset = interpolate_offset(first_event, before, after)
        result.append({
            'iteration': iteration, 'seed': seed, 'batch': batch,
            'start_ns': lo + (start_offset if node else 0),
            'end_ns': hi + (end_offset if node else 0),
            'client_first_event_ns': first_event + (first_offset if node else 0),
            'start_offset_ns': start_offset if node else 0,
            'end_offset_ns': end_offset if node else 0,
            'clock_rtt_bound_ns': max(before['best']['rtt_ns'], after['best']['rtt_ns']),
        })
    assert len(result) == 50
    return result
