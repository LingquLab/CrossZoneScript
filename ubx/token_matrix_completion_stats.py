"""汇总 EP32 正式矩阵；Dispatch Event 排除 sleep，设备内跨度按同一rank计算。

Summarize validated rank/round records without subtracting clocks across ranks.
"""
import csv
import json
import statistics
import struct
from pathlib import Path


def profile_durations(path, frequency):
    data = Path(path).read_bytes()
    header = struct.unpack_from('<8sHHHHHBBI16sQ', data)
    assert header[1:7] == (1, 0, 48, 16, 24, 1) and header[-1] == len(data)
    offset, intervals = 48, []
    for _ in range(header[8]):
        lane, count, dropped, flags, size = struct.unpack_from('<IIIIQ', data, offset)
        assert dropped == 0 and flags == 1 and size == 24 + count * 16
        if lane & 65535 < 56:
            records = [struct.unpack_from('<QII', data, offset + 24 + i * 16) for i in range(count)]
            begin = [t for t, event, _ in records if event == 1]
            end = [t for t, event, _ in records if event == 2]
            assert len(begin) == len(end) == 1 and end[0] > begin[0]
            intervals.append((begin[0], end[0]))
        offset += size
    assert len(intervals) == 56 and offset == len(data) and frequency > 0
    scale = 1e6 / frequency
    return ((max(b for _, b in intervals) - min(a for a, _ in intervals)) * scale,
            max(b - a for a, b in intervals) * scale)


def quantile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lo = int(position)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo)


def write_csv(path, rows, columns=None):
    if not rows:
        return
    with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def summarize_case(directory, config):
    rows = []
    for node in range(2):
        root = Path(directory) / ('node%d' % node)
        result = json.loads((root / 'result.json').read_text())
        assert result['status'] == 'PASS' and len(result['ranks']) == 16
        assert result['bs'] == config['bs'] and result['max_tokens'] == config['mt']
        assert result['profiling'] == (config['profile'] == 'on')
        assert result['rounds'] == 15 and result['warmup'] == 5
        assert all(r['correct'] and r['exit'] == 0 for r in result['ranks'])
        for rank in range(node * 16, (node + 1) * 16):
            record_dir = root / ('rank-%d' % rank) / 'records'
            summary_files = list(record_dir.glob('*.summary.json'))
            summaries = [json.loads(p.read_text()) for p in summary_files]
            by_round = {summary['round']: path for path, summary in zip(summary_files, summaries)}
            assert len(summaries) == 15 and sorted(s['round'] for s in summaries) == list(range(15))
            for summary in summaries:
                assert summary['rank'] == rank and summary['correctness'] and summary['call_includes_sleep']
                assert summary['max_tokens'] == config['mt'] and summary['batch'] == config['bs']
                assert bool(summary['warmup']) == (summary['round'] < 5)
                row = dict(bs=config['bs'], max_tokens=config['mt'], profiling=config['profile'],
                           rank=rank, node=node, round=summary['round'], warmup=bool(summary['warmup']),
                           correctness=True, event_us=summary['dispatch_event_us'],
                           event_includes_sleep=False, device_span_us=None, max_core_us=None)
                if config['profile'] == 'on':
                    stem = str(by_round[summary['round']])[:-len('.summary.json')]
                    clock = json.loads(Path(stem + '.clock.json').read_text())
                    row['device_span_us'], row['max_core_us'] = profile_durations(
                        stem + '.records.bin', clock['cycles_per_second'])
                rows.append(row)
    assert len(rows) == 480 and len({(r['rank'], r['round']) for r in rows}) == 480
    measured = [r for r in rows if not r['warmup']]
    assert len(measured) == 320
    result = dict(bs=config['bs'], max_tokens=config['mt'], profiling=config['profile'],
                  status='PASS', ranks=32, warmup=5, measured_rounds=10, measured_rank_rounds=320,
                  event_rank_round_mean_us=statistics.mean(r['event_us'] for r in measured), failure_reason=None)
    rank_means = [statistics.mean(r['event_us'] for r in measured if r['rank'] == rank) for rank in range(32)]
    result.update(event_rank_mean_min_us=min(rank_means), event_rank_mean_median_us=statistics.median(rank_means),
                  event_rank_mean_max_us=max(rank_means))
    for metric in ['event_us', 'device_span_us', 'max_core_us']:
        available = [r for r in measured if r[metric] is not None]
        if not available:
            result[metric + '_rank_round_mean'] = None
            for name in ['mean', 'p95', 'minimum', 'maximum']:
                result[metric + '_per_round_slowest_' + name] = None
            continue
        values = [max(r[metric] for r in available if r['round'] == roundno) for roundno in range(5, 15)]
        result[metric + '_rank_round_mean'] = statistics.mean(r[metric] for r in available)
        result[metric + '_per_round_slowest_mean'] = statistics.mean(values)
        result[metric + '_per_round_slowest_p95'] = quantile(values, .95)
        result[metric + '_per_round_slowest_minimum'] = min(values)
        result[metric + '_per_round_slowest_maximum'] = max(values)
    write_csv(Path(directory) / 'rank-rounds.csv', sorted(rows, key=lambda r: (r['rank'], r['round'])))
    return result, rows


def write_report(output, state, all_rows):
    output = Path(output)
    summaries = [c['summary'] for c in state['cases'] if c.get('summary')]
    write_csv(output / 'summary.csv', summaries)
    write_csv(output / 'all-rank-rounds.csv', all_rows)
    (output / 'summary.json').write_text(json.dumps(summaries, indent=2), encoding='utf-8')
    lines = ['# UBX EP32 BS32/64/128 × maxTokens 1/2/4 × profiling OFF/ON', '',
             '服务器：90.90.93.83 + 90.90.93.86；代码版本：5dad797c1711f4208f5ac2ec873b1943f7d39be9。',
             'FP8 e4m3、H=3584、TopK=8、384 专家；路由 seed=20261127；每项预热5轮、正式10轮。', '',
             'Event 使用 dispatch_start 到 dispatch_end，排除前置 device sleep-at 和后置轮间 barrier。',
             'Device span 仅在 profiling ON 时由同一 rank 的56核起止记录计算，不跨设备相减绝对时钟。',
             '主表统计每轮最慢 rank，再对10个正式轮求均值；原始逐 rank/逐轮数据另存 CSV。', '',
             '| BS | maxTokens | profiling | Event μs | Device span μs | 正确性 |',
             '|---:|---:|:---:|---:|---:|:---:|']
    for row in summaries:
        span = row['device_span_us_per_round_slowest_mean']
        event = row['event_us_per_round_slowest_mean']
        lines.append('| %d | %d | %s | %s | %s | %s |' % (
            row['bs'], row['max_tokens'], row['profiling'].upper(),
            '无有效结果' if event is None else '%.3f' % event,
            '未采集' if span is None and row['status'] == 'PASS' else '无有效结果' if span is None else '%.3f' % span,
            row['status']))
    lines.extend(['', '已记录：%d / 18；通过：%d。状态：%s。' % (
        len(summaries), sum(r['status'] == 'PASS' for r in summaries), state['status']), '',
                  'cases/ 保存每项双方 result.json、全部 summary/clock 数据与 profiling ON 原始二进制记录；',
                  'archives/ 保存从服务器复制并校验 SHA-256 的结果归档。',
                  '本次运行不修改服务器 sysctl、驱动或源码。'])
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
