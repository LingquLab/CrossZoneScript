"""Parse only named Combine tasks from official msprof CSV exports."""
import csv
import math
from pathlib import Path
import statistics


def summarize(values):
    if not values or not all(math.isfinite(v) and v > 0 for v in values):
        raise ValueError('INVALID_DURATION_SAMPLES')
    ordered = sorted(values)
    return {'samples': len(values), 'min_us': min(values), 'mean_us': statistics.mean(values),
            'median_us': statistics.median(values), 'p95_us': ordered[math.ceil(.95*len(ordered))-1],
            'max_us': max(values), 'stddev_us': statistics.pstdev(values)}


def read_rank(directory, rank, warmup=10, measured=50):
    files = sorted(Path(directory).rglob('op_summary*.csv'))
    records = {}
    schemas = []
    names = set()
    for path in files:
        with path.open(encoding='utf-8-sig', newline='') as source:
            reader = csv.DictReader(source)
            fields = reader.fieldnames or []
            normalized = {key.lower().replace(' ', ''): key for key in fields}
            duration = normalized.get('taskduration(us)')
            start = normalized.get('taskstarttime(us)')
            schemas.append(fields)
            if not duration or not start:
                continue
            for row in reader:
                label = ' '.join(str(value) for key,value in row.items() if key and 'name' in key.lower())
                if label:
                    names.add(label[:100])
                if 'pooled_combine_snapshot' not in label:
                    continue
                key = tuple((column,row.get(column,'')) for column in fields)
                records[key] = (float(row[start]),float(row[duration]))
    ordered = sorted(records.values())
    if len(ordered) != warmup+measured:
        return {'rank': rank, 'status': 'FAIL', 'reason': 'KERNEL_SAMPLE_COUNT',
                'expected': warmup+measured, 'actual': len(ordered), 'csv_files': len(files),
                'columns': schemas[:1], 'task_names': sorted(names)[:4]}
    samples = [duration for _,duration in ordered[warmup:]]
    return {'rank':rank,'status':'PASS','profiled_tasks':len(ordered),'warmup_discarded':warmup,
            'samples_us':samples,'statistics':summarize(samples)}
