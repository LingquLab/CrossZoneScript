"""流式聚合用户归档；所有时间都在单 rank 的计时域内计算。"""
import ast
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import tarfile


def stats(values):
    values = sorted(values)
    if not values:
        return None
    def q(p):
        x = (len(values) - 1) * p
        return values[math.floor(x)] * (1 - x % 1) + values[math.ceil(x)] * (x % 1)
    return dict(n=len(values), min=values[0], p50=q(.5), p95=q(.95), max=values[-1], mean=sum(values)/len(values))


def union(intervals):
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def length(intervals):
    return sum(b-a for a, b in intervals)


archive_path = Path(ARCHIVE)
result = dict(status='failed', archive=ARCHIVE, read_only=True, npu_workloads_started=False)
try:
    assert archive_path.is_file(), 'archive_not_found'
    digest = hashlib.sha256()
    with archive_path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    result.update(archive_bytes=archive_path.stat().st_size, archive_sha256=digest.hexdigest())
    files = Counter()
    data = defaultdict(lambda: dict(csv={}, json={}))
    configurations = []
    workers = []
    pmu_files = []
    summary_lines = []
    regular_bytes = 0
    member_count = 0
    with tarfile.open(archive_path, mode='r|gz') as archive:
        for member in archive:
            member_count += 1
            if not member.isfile():
                continue
            regular_bytes += member.size
            name = member.name
            leaf = Path(name).name
            files[Path(name).suffix] += 1
            match = re.search(r'^(.*)/node(\d+)/case(\d+)_bs(\d+)_shared(\d+)/rank(\d+)_timer\.(csv|json)$', name)
            if match:
                variant, node, case, bs, shared, rank, extension = match.groups()
                rank, bs, node = int(rank), int(bs), int(node)
                group = data[(variant, bs, int(shared))]
                assert rank not in group[extension], 'duplicate_rank_trace'
                assert member.size <= 32*1024*1024, 'unexpected_large_single_trace'
                content = archive.extractfile(member).read()
                if extension == 'json':
                    trace = json.loads(content)
                    meta = trace.get('metadata', {})
                    selected = {k: meta.get(k) for k in ('timer_protocol', 'cycles_per_us', 'raw_event_count', 'visible_event_count', 'kernel_span_us', 'recorder', 'clock', 'clock_alignment', 'origin_cycle')}
                    selected['trace_x_events'] = sum(e.get('ph') == 'X' for e in trace.get('traceEvents', []))
                    selected['trace_instant_events'] = sum(e.get('ph') == 'i' for e in trace.get('traceEvents', []))
                    group['json'][rank] = selected
                else:
                    reader = csv.DictReader(io.StringIO(content.decode('utf-8-sig'), newline=''))
                    families = defaultdict(list)
                    by_lane = defaultdict(lambda: defaultdict(list))
                    cores = defaultdict(set)
                    completion = Counter()
                    invalid = 0
                    count = 0
                    kernels = []
                    for row in reader:
                        count += 1
                        a, b = int(row['start_cycle']), int(row['end_cycle'])
                        core, lane, family = int(row['core']), row['lane'], row['family']
                        assert int(row['rank']) == rank, 'csv_rank_mismatch'
                        invalid += int(b < a or a <= 0)
                        families[family].append((a, b))
                        by_lane[family][(core, lane)].append((a, b))
                        cores[lane].add(core)
                        if family == 'KERNEL_TIMING':
                            kernels.append((a, b, core, lane))
                        if row.get('completion'):
                            completion[row['completion']] += 1
                    assert kernels, 'kernel_envelope_missing'
                    start = min(k[0] for k in kernels)
                    end = max(k[1] for k in kernels)
                    finish = max(kernels, key=lambda k: k[1])
                    family_metrics = {}
                    for family, intervals in families.items():
                        coverage = union(intervals)
                        lane_union = [length(union(v)) for v in by_lane[family].values()]
                        family_metrics[family] = dict(count=len(intervals),
                            span_cycles=max(b for a, b in intervals)-min(a for a, b in intervals),
                            union_cycles=length(coverage), max_lane_union_cycles=max(lane_union),
                            max_interval_cycles=max(b-a for a, b in intervals),
                            first_offset_cycles=min(a for a, b in intervals)-start,
                            last_offset_cycles=max(b for a, b in intervals)-start)
                    work_names = ('AIV_DISPATCH_BLOCK', 'AIV_SWIGLU_TILE', 'AIV_SHARED_SWIGLU_TILE', 'AIV_COMBINE_BLOCK')
                    groups = {'dispatch': families.get('AIV_DISPATCH_BLOCK', []),
                              'swiglu': families.get('AIV_SWIGLU_TILE', []) + families.get('AIV_SHARED_SWIGLU_TILE', []),
                              'combine': families.get('AIV_COMBINE_BLOCK', [])}
                    work_union = length(union([v for n in work_names for v in families.get(n, [])]))
                    overlap = {}
                    for left, right in (('dispatch', 'swiglu'), ('swiglu', 'combine'), ('dispatch', 'combine')):
                        overlap[left + '_' + right] = (length(union(groups[left])) + length(union(groups[right])) - length(union(groups[left] + groups[right])))
                    group['csv'][rank] = dict(node=node, events=count, invalid_intervals=invalid,
                        kernel_start_cycle=start, kernel_end_cycle=end, kernel_cycles=end-start,
                        latest_lane=dict(core=finish[2], lane=finish[3]),
                        observed_cores={k:len(v) for k,v in cores.items()}, completion_tags=dict(completion),
                        families=family_metrics, work_union_cycles=work_union, overlap_cycles=overlap)
                continue
            if leaf.endswith('_msprof.csv') or leaf == 'kernel_distributions.json':
                pmu_files.append(dict(name=name, bytes=member.size))
            if leaf in ('config.json', 'code_sync.json', 'receipt.json') and member.size <= 2*1024*1024:
                obj = json.load(archive.extractfile(member))
                if isinstance(obj, dict):
                    fields = ('commit', 'revision', 'timer', 'clock', 'clock_align', 'measure_timer', 'num_tokens', 'num_processes', 'hosts', 'routing', 'combine_policy', 'world_size', 'iterations')
                    configurations.append(dict(name=name, fields={k:obj[k] for k in fields if k in obj}))
            elif leaf == 'worker.py' and member.size <= 128*1024:
                source = archive.extractfile(member).read()
                tree = ast.parse(source)
                flags = sorted({n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.fullmatch(r'--[a-zA-Z0-9_-]+', n.value)})
                imports = sorted({n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module})
                calls = Counter()
                for n in ast.walk(tree):
                    if isinstance(n, ast.Call):
                        target = ast.unparse(n.func)
                        if len(target)<80: calls[target] += 1
                workers.append(dict(name=name, sha256=hashlib.sha256(source).hexdigest(), flags=flags, imports=imports, call_targets=dict(calls)))
            elif leaf.startswith('summary_') and leaf.endswith('.log') and member.size <= 65536:
                text = archive.extractfile(member).read().decode(errors='replace')
                lines = [line[:240] for line in text.splitlines() if re.fullmatch(r'[\s\d.eE+%|:,_()/A-Za-z-]+', line) and not any(word in line.lower() for word in ('password','token','secret','authorization'))]
                summary_lines.append(dict(name=name, numeric_summary_lines=lines[:14]))

    summaries = []
    rank_details = []
    for (variant, bs, shared), group in sorted(data.items()):
        csv_ranks, json_ranks = set(group['csv']), set(group['json'])
        ranks = sorted(csv_ranks & json_ranks)
        check = dict(csv_ranks=len(csv_ranks), json_ranks=len(json_ranks), missing_csv=sorted(set(range(64))-csv_ranks),
                     missing_json=sorted(set(range(64))-json_ranks), invalid_intervals=0, event_count_mismatches=[], kernel_span_mismatches=[], visible_event_mismatches=[])
        per_rank = []
        all_families = set()
        for rank in ranks:
            c, j = group['csv'][rank], group['json'][rank]
            freq = j.get('cycles_per_us')
            assert isinstance(freq,(int,float)) and freq>0, 'cycles_per_us_missing'
            kernel_us = c['kernel_cycles']/freq
            check['invalid_intervals'] += c['invalid_intervals']
            if c['events'] != j['raw_event_count']: check['event_count_mismatches'].append(rank)
            if j['visible_event_count'] != j['trace_x_events'] + j['trace_instant_events']: check['visible_event_mismatches'].append(rank)
            if abs(kernel_us-j['kernel_span_us'])>1e-6: check['kernel_span_mismatches'].append(rank)
            family = {name:{k:(v/freq if k.endswith('_cycles') else v) for k,v in m.items()} for name,m in c['families'].items()}
            family = {name:{k.replace('_cycles','_us'):v for k,v in values.items()} for name,values in family.items()}
            all_families.update(family)
            row = dict(rank=rank,node=c['node'],kernel_span_us=kernel_us,families=family,
                latest_lane=c['latest_lane'],events=c['events'],observed_cores=c['observed_cores'],
                completion_tags=c['completion_tags'],work_union_us=c['work_union_cycles']/freq,
                overlap_us={k:v/freq for k,v in c['overlap_cycles'].items()},clock_alignment=j['clock_alignment'])
            per_rank.append(row)
        spans = [r['kernel_span_us'] for r in per_rank]
        phases = {}
        for name in sorted(all_families):
            rows = [r['families'][name] for r in per_rank if name in r['families']]
            phases[name] = dict(ranks_present=len(rows),events=sum(r['count'] for r in rows),
                span_us=stats([r['span_us'] for r in rows]),union_us=stats([r['union_us'] for r in rows]),
                max_lane_union_us=stats([r['max_lane_union_us'] for r in rows]),
                max_interval_us=max(r['max_interval_us'] for r in rows),
                first_offset_us=stats([r['first_offset_us'] for r in rows]),last_offset_us=stats([r['last_offset_us'] for r in rows]))
        node_stats = {str(node):stats([r['kernel_span_us'] for r in per_rank if r['node']==node]) for node in range(8)}
        slowest = sorted(per_rank,key=lambda r:r['kernel_span_us'],reverse=True)[:5]
        summary = dict(variant=variant,tokens_per_rank=bs,shared=shared,coverage=check,
            timer_protocols=sorted({j['timer_protocol'] for j in group['json'].values()}),
            cycles_per_us=sorted({j['cycles_per_us'] for j in group['json'].values()}),
            clocks=dict(Counter(j['clock'] for j in group['json'].values())),
            kernel_span_us_across_ranks=stats(spans),rank_duration_range_us=max(spans)-min(spans),
            events=stats([r['events'] for r in per_rank]),observed_core_configurations=sorted({json.dumps(r['observed_cores'],sort_keys=True) for r in per_rank}),
            phases=phases,nodes=node_stats,
            slowest_ranks=[dict(rank=r['rank'],node=r['node'],kernel_span_us=r['kernel_span_us'],latest_lane=r['latest_lane']) for r in slowest],
            work_union_us=stats([r['work_union_us'] for r in per_rank]),
            overlaps_us={k:stats([r['overlap_us'][k] for r in per_rank]) for k in ('dispatch_swiglu','swiglu_combine','dispatch_combine')})
        summaries.append(summary)
        rank_details.append(dict(variant=variant,tokens_per_rank=bs,ranks=per_rank))
    destination = Path(ROOT)/'.megamoe-runs/analysis/pr22-provided-archive'
    destination.mkdir(parents=True,exist_ok=True)
    full = dict(archive=ARCHIVE,archive_sha256=result['archive_sha256'],summaries=summaries,rank_details=rank_details)
    (destination/'full_statistics.json').write_text(json.dumps(full,indent=2),encoding='utf-8')
    result.update(status='passed',member_count=member_count,regular_uncompressed_bytes=regular_bytes,file_types=dict(files),
        configuration_metadata=configurations,worker_static_metadata=workers,pmu_file_count=len(pmu_files),pmu_files=pmu_files[:12],
        archive_summary_lines=summary_lines,summaries=summaries,full_statistics=str(destination/'full_statistics.json'))
except Exception as exc:
    result.update(error_type=type(exc).__name__,reason=str(exc)[:240] if isinstance(exc,AssertionError) else 'archive_aggregation_failed')
print(json.dumps(result))
