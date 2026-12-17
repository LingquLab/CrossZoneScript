"""核对64rank连续提交窗口，按kernel/task分组统计并生成trace身份清单。"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
from recv_v5_block_analysis import collect_trace, summarize_blocks


def describe(values):
    values = list(values)
    if not values or any(not math.isfinite(x) or x < 0 for x in values):
        raise ValueError('统计样本必须非空且为非负有限值')
    ordered = sorted(values)
    position = (len(ordered) - 1) * .95
    index = int(position)
    mean = statistics.mean(values)
    sd = statistics.stdev(values) if len(values) > 1 else 0.
    return dict(count=len(values), mean=mean, median=statistics.median(values),
                min=ordered[0], max=ordered[-1],
                p95=ordered[index] + (ordered[min(index + 1, len(ordered) - 1)] - ordered[index]) * (position - index),
                standard_deviation=sd, standard_deviation_ddof=1,
                coefficient_of_variation=sd / mean if mean else None)


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            result.update(chunk)
    return result.hexdigest()


def analyze(root, variant):
    expected_header = {
        "baseline": "f0080e2af5fab28d7611256f8d6da5c3d034247071fd87385ca0abaf8f684ea9",
        "candidate": "9197f90fa1957cec20c19f77032394db1149c430c0a9a74d6d1816e4667964a1"}[variant]
    block_records = []
    native_kernel_spans = []
    metadata_times = []
    groups = {}
    identities = []
    manifest = []
    for rank in range(64):
        directory = root / f'rank{rank:04d}'
        metadata = json.loads((directory / 'capture.json').read_text())
        assert metadata['rank'] == rank and metadata['world_size'] == 64
        assert metadata['deepgemm_revision'] == '7e4da1ac9e94d52dea6f2a0a3b2126b8924b3ea0'
        assert metadata['hccl_npu_socket_port_range'] == 'auto'
        assert metadata['variant'] == variant and metadata['timer_protocol'] == 5
        assert metadata['macro0_reference_revision'] == 'cace93c23b49dd91d9cdec49e59d297d7ab6abc2'
        assert metadata['validation_scope'].startswith('balanced 256/128 only;')
        assert metadata['extension_sha256'] == '64d401bc786698522df81f6ecb95d21eae98daa87c9bec6f42da906233349f73'
        assert len(metadata['correctness_cases']) == 5
        assert len(metadata['native_mte_correctness']) == 5 and all(x['status']=='PASS' for x in metadata['native_mte_correctness'])
        assert metadata['resource_locks_used'] is False
        assert metadata['tilexr_revision'] == '365cb557d05ffa9d94e5d04b41596d08a3df0385'
        assert metadata['timer_in_performance'] and metadata['timer_diagnostic_samples'] == 3
        assert metadata['batch_size'] == 256 and metadata['allocation_capacity'] == 256
        if 'workspace_with_clock_bytes' in metadata:
            assert metadata['workspace_with_clock_bytes'] == 931143680
            assert metadata['workspace_with_clock_bytes'] <= metadata['sdk_payload_bytes']
        assert metadata['header_sha256'] == metadata['source_header_sha256']
        assert metadata['header_sha256'] == expected_header
        assert metadata['whole_source_unmodified'] is False
        assert metadata['host_compatibility']['compatible_sha256'] == 'b1e24c2c31e67887dba4adc274bd8298ce25384c3ee35bfbb973058f8b161825'
        assert metadata['padding_calls'] == 20 and metadata['submitted_calls'] == 30
        assert metadata['discarded_calls'] == 5 and metadata['retained_calls'] == 25
        identities.append(metadata)
        files = list(directory.rglob('kernel_details*.csv'))
        assert len(files) == 1, (rank, files)
        with files[0].open(encoding='utf-8-sig', newline='') as stream:
            records = list(csv.DictReader(stream))
        padding = [row for row in records
                   if row.get('Name', '') in ('Exp', 'aclnnExp_ExpAiCore_Exp')
                   or row.get('Name', '').startswith('Exp_')]
        assert len(padding) == 20, ('padding count', rank)
        local = {}
        for row in records:
            name = row.get('Name', row.get('Kernel Name', ''))
            if 'mega_moe' not in name:
                continue
            key = (name, row.get('Task Type'), row.get('Type'),
                   row.get('Accelerator Core', 'N/A'))
            local.setdefault(key, []).append(row)
        assert local, ('missing target kernel', rank)
        assert max(float(row['Start Time(us)']) for row in padding) <= min(
            float(row['Start Time(us)']) for rows in local.values() for row in rows), ('padding order', rank)
        for key, rows in local.items():
            assert len(rows) == 30, (rank, key, len(rows))
            rows.sort(key=lambda row: float(row['Start Time(us)']))
            groups.setdefault(key, {})[rank] = rows[5:]
        for sample in range(3):
            trace = directory / f'timer-trace-{sample}' / f'rank{rank:04d}_timer.json'
            data = json.loads(trace.read_text())
            events = data['traceEvents']
            block_records.extend(collect_trace(data, rank, sample))
            native_kernel_spans.append(dict(rank=rank, sample=sample, duration_us=data['metadata']['kernel_span_us']))
            metadata_times.extend(dict(rank=rank, sample=sample, tid=event['tid'], duration_us=event['dur'])
                for event in events if event.get('ph') == 'X' and event.get('name') == 'AIV_METADATA')
            assert any(event.get('ph') == 'X' for event in events), ('empty timer', rank, sample)
            assert all(event.get('pid') == rank for event in events), ('trace rank', rank, sample)
            manifest.append(dict(rank=rank, sample=sample, path=str(trace.relative_to(root)),
                                 bytes=trace.stat().st_size, sha256=digest(trace)))
    for field in ('deepgemm_revision', 'tilexr_revision', 'extension_sha256', 'header_sha256',
                  'tilexr_library_sha256', 'torch_version', 'torch_npu_version', 'cann_root', 'host_compatibility'):
        assert len({json.dumps(row[field], sort_keys=True) for row in identities}) == 1, field
    details = []
    for key, ranks in groups.items():
        assert set(ranks) == set(range(64)), ('missing rank group', key)
        per_rank = []
        all_duration, all_wait = [], []
        for rank, rows in sorted(ranks.items()):
            duration = [float(row['Duration(us)']) for row in rows]
            wait = [float(row['Wait Time(us)']) for row in rows]
            assert min(duration) > 0
            all_duration.extend(duration)
            all_wait.extend(wait)
            per_rank.append(dict(rank=rank, duration_us=describe(duration), wait_us=describe(wait),
                duration_samples_us=duration, wait_samples_us=wait))
        iterations = []
        for iteration in range(25):
            values = [float(ranks[rank][iteration]['Duration(us)']) for rank in range(64)]
            iterations.append(dict(iteration=iteration + 6, duration_us=describe(values),
                                   fastest_rank=values.index(min(values)), slowest_rank=values.index(max(values))))
        means = [row['duration_us']['mean'] for row in per_rank]
        details.append(dict(kernel_name=key[0], task_type=key[1], raw_type_value=key[2], accelerator_core=key[3],
                            grouping_columns=['Name', 'Task Type if present', 'Type if present', 'Accelerator Core'],
                            pooled_duration_us=describe(all_duration), pooled_wait_us=describe(all_wait),
                            per_rank=per_rank, per_iteration=iterations,
                            fastest_mean_rank=means.index(min(means)), slowest_mean_rank=means.index(max(means)),
                            slowest_rank_per_iteration_us=describe(row['duration_us']['max'] for row in iterations)))
    return dict(status='PASS', variant=variant, ranks=64, batch_size=256, allocation_capacity=256,
                validation_scope=identities[0]['validation_scope'],
                receive_block_statistics=summarize_blocks(block_records, describe),
                native_timer_kernel_spans=native_kernel_spans, aiv_metadata_records=metadata_times,
                whole_source_unmodified=False, host_compatibility=identities[0]['host_compatibility'],
                workspace_bytes_recorded_in_capture=all('workspace_with_clock_bytes' in row for row in identities),
                submitted_per_rank=30, discarded_per_rank=5,
                retained_per_rank=25, timer_in_performance=True, kernel_details=details,
                trace_json_files=len(manifest), trace_manifest=manifest, identities=identities,
                scope='balanced256 profiler tasks and native traces only; uniform256 macro0 timeout remains unresolved',
                end_to_end_latency=None, aiv_metadata='separate native timer events',
                complete_receive_block='direct native v5 block envelope; separate from profiler kernel/task and AIV_METADATA')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--variant', choices=('baseline','candidate'), required=True)
    args = parser.parse_args()
    result = analyze(args.root, args.variant)
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: result[key] for key in ('status', 'ranks', 'trace_json_files')}))
