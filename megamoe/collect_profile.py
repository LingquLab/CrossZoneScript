#!/usr/bin/env python3
# 功能：按 rank、原始 kernel 名和 Task Type 校验30次记录，统计后25次，不合并不同任务。
# 调用关系：在全部 profiler 导出完成后运行；仅处理 CPU 文件，不访问 NPU。
import argparse
import csv
import json
import math
from pathlib import Path
import statistics


def describe(values):
    ordered = sorted(values)
    if not ordered or any(not math.isfinite(v) or v < 0 for v in ordered):
        raise ValueError('统计值必须非空、有限且非负')
    position = .95 * (len(ordered) - 1)
    low, high = math.floor(position), math.ceil(position)
    mean = statistics.fmean(ordered)
    std = statistics.stdev(ordered) if len(ordered) > 1 else 0.
    return dict(count=len(ordered), mean=mean, median=statistics.median(ordered),
        min=ordered[0], max=ordered[-1], p95=ordered[low] +
        (position - low) * (ordered[high] - ordered[low]),
        standard_deviation=std, standard_deviation_ddof=1,
        coefficient_of_variation=std / mean if mean else None)


def read_samples(directory):
    groups = {}
    files = sorted(directory.rglob('kernel_details.csv'))
    if not files:
        raise ValueError(f'{directory}: 未发现原始 kernel_details.csv')
    for path in files:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            columns = set(reader.fieldnames or [])
            duration = next((k for k in ['Task Duration(us)', 'Task Duration(μs)', 'Duration(us)', 'Duration(μs)'] if k in columns), None)
            start = next((k for k in ['Task Start Time(us)', 'Task Start Time(ns)', 'Start Time(us)', 'Start Time(ns)'] if k in columns), None)
            kind = next((k for k in ['Task Type', 'TaskType', 'Accelerator Core'] if k in columns), None)
            names = [k for k in ['Kernel Name', 'KernelName', 'kernelName', 'Op Name', 'OP Type', 'Op Type', 'Name'] if k in columns]
            if not duration or not start or not kind or not names:
                raise ValueError(f'{path}: 缺少名称、Task Type、开始时间或耗时字段')
            for row in reader:
                name = next((row[k] for k in names if row.get(k) and 'mega_moe' in row[k].lower()), None)
                if name is None:
                    continue
                wait_column = next((k for k in ['Task Wait Time(us)', 'Wait Time(us)'] if k in columns), None)
                wait = row.get(wait_column) if wait_column else None
                value = dict(start_us=float(row[start]) / (1000 if start.endswith('(ns)') else 1),
                    duration_us=float(row[duration]),
                    wait_us=float(wait) if wait not in (None, '', 'N/A') else None,
                    task_type_source=kind)
                if (not math.isfinite(value['start_us']) or value['start_us'] < 0 or
                        not math.isfinite(value['duration_us']) or value['duration_us'] <= 0):
                    raise ValueError(f'{path}: 非法开始时间或 duration')
                if value['wait_us'] is not None and (not math.isfinite(value['wait_us']) or value['wait_us'] < 0):
                    raise ValueError(f'{path}: 非法 wait')
                groups.setdefault((name, row[kind]), []).append(value)
    if not groups:
        raise ValueError(f'{directory}: 未发现 MegaMoE 目标记录')
    for key, rows in groups.items():
        rows.sort(key=lambda row: row['start_us'])
        if len(rows) != 30:
            raise ValueError(f'{directory}: {key} 实际{len(rows)}条，必须恰好30条')
    return groups


def collect(root):
    ranks = {}
    expected = dict(world_size=64, submitted_calls=30, discarded_calls=5,
        retained_calls=25, padding_calls=20, padding_shape=[20000, 30000],
        padding_dtype='float32', hidden=5120, intermediate_hidden=2304,
        experts=384, shared_experts=1, topk=6, batch_size=1024,
        op_mode='full', routing='balanced', activation='swiglu',
        activation_clamp=7., output_dtype='bfloat16', timer=False, clock_align=False,
        dispatch='tilexr-urma', combine='tilexr-urma-v0', low_latency=True,
        padding_prepare_warmup_calls=1, routed_calls_including_preparation=32,
        final_expert_counts=[32768] * 6, allreduce_prepare_calls=1,
        allreduce_prepare_synchronizations=1, ra_owner='HCCL; TileXR explicit attach')
    for rank in range(64):
        directory = root / f'rank{rank:04d}'
        metadata = json.loads((directory / 'capture.json').read_text())
        if metadata['rank'] != rank or any(metadata.get(k) != v for k, v in expected.items()):
            raise ValueError(f'rank {rank}: 采集参数不一致')
        ranks[rank] = dict(metadata=metadata, groups=read_samples(directory))
    keys = set(ranks[0]['groups'])
    identity_fields = ['deepgemm_revision', 'tilexr_revision', 'header_sha256',
                       'extension_sha256', 'tilexr_library_sha256', 'tilexr_patch_sha256', 'deepgemm_patch_sha256']
    for rank, record in ranks.items():
        if set(record['groups']) != keys:
            raise ValueError(f'rank {rank}: kernel/Task Type 集合不同')
        for field in identity_fields:
            if record['metadata'][field] != ranks[0]['metadata'][field]:
                raise ValueError(f'rank {rank}: {field} 身份不同')
    details = []
    for key in sorted(keys):
        rank_results = []
        selected = {}
        for rank, record in ranks.items():
            rows = record['groups'][key]
            tail = rows[5:]
            selected[rank] = tail
            waits = [row['wait_us'] for row in tail]
            rank_results.append(dict(rank=rank, host_index=rank // 8, device=rank % 8,
                raw_count=30, discarded=5, retained=25,
                duration_us=describe([row['duration_us'] for row in tail]),
                wait_us=describe(waits) if all(v is not None for v in waits) else None,
                raw_samples=rows))
        paired = []
        for index in range(25):
            values = [selected[rank][index]['duration_us'] for rank in range(64)]
            paired.append(dict(call_index=index + 6, min_us=min(values), max_us=max(values),
                median_us=statistics.median(values), range_us=max(values) - min(values),
                fastest_rank=values.index(min(values)), slowest_rank=values.index(max(values))))
        fastest = min(rank_results, key=lambda row: row['duration_us']['mean'])
        slowest = max(rank_results, key=lambda row: row['duration_us']['mean'])
        pooled = [row['duration_us'] for rows in selected.values() for row in rows]
        pooled_wait = [row['wait_us'] for rows in selected.values() for row in rows]
        sources = {row['task_type_source'] for record in ranks.values() for row in record['groups'][key]}
        if len(sources) != 1:
            raise ValueError(f'{key}: 任务分类来源列不同')
        details.append(dict(kernel_name=key[0], task_type=key[1], task_type_source=sources.pop(), per_rank=rank_results,
            pooled_duration_us=describe(pooled), per_iteration=paired,
            pooled_wait_us=describe(pooled_wait) if all(v is not None for v in pooled_wait) else None,
            rank_mean_duration_us=describe([row['duration_us']['mean'] for row in rank_results]),
            fastest_mean_duration_us=fastest['duration_us']['mean'],
            slowest_mean_duration_us=slowest['duration_us']['mean'],
            slowest_rank_duration_us=describe([row['max_us'] for row in paired]),
            cross_rank_range_us=describe([row['range_us'] for row in paired]),
            fastest_mean_rank=fastest['rank'], slowest_mean_rank=slowest['rank']))
    return dict(measurement='raw profiler kernel/task duration; types remain separate',
        ranks=64, submitted_per_rank=30, discarded_per_group=5, retained_per_group=25,
        end_to_end_latency=None, aiv_metadata_time=None,
        standard_deviation_ddof=1, p95_method='linear interpolation',
        configuration=ranks[0]['metadata'], kernel_details=details)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    result = collect(args.directory)
    (args.directory / 'kernel_details.json').write_text(json.dumps(result, indent=2))
    summary = [{k: d[k] for k in ['kernel_name', 'task_type', 'pooled_duration_us',
               'slowest_rank_duration_us', 'fastest_mean_rank', 'slowest_mean_rank']}
               for d in result['kernel_details']]
    print(json.dumps(dict(ranks=64, kernel_details=summary)))


if __name__ == '__main__':
    main()
