"""只读复算两个已通过批次的 CQE 离散程度，不启动 NPU 任务。"""
import decimal
import json
import math
import pathlib
import statistics

CASES = [
    dict(per_peer=32, revision='72abbbbaa2f5aa073fd4dc159ecbc65740369267',
         directory='/root/ubx79-shared48-72abbbb-yHFIFvXU/shared-jetty48-each32-wqe16-across-matrix/same_zone_across_4p/wqe16/tokens1536/attempt-20261223T011858/output/wqe16/same_zone_across_4p/tokens1536',
         result='/root/ubx79-shared48-72abbbb-yHFIFvXU/shared-jetty48-each32-wqe16-across-matrix/same_zone_across_4p/wqe16/tokens1536/result.json', system_mean_us=105.85122298348104),
    dict(per_peer=16, revision='7efede6595227864d72e5464d1dcd641eb3855df',
         directory='/root/ubx79-shared48-each16-7efede6-ELOToMbJ/shared-jetty48-each16-wqe16-across-matrix/same_zone_across_4p/wqe16/tokens768/attempt-20261223T090057/output/wqe16/same_zone_across_4p/tokens768',
         result='/root/ubx79-shared48-each16-7efede6-ELOToMbJ/shared-jetty48-each16-wqe16-across-matrix/same_zone_across_4p/wqe16/tokens768/result.json', system_mean_us=55.45383563763751),
]

def stats(values):
    return dict(min=min(values), mean=statistics.mean(values), median=statistics.median(values), max=max(values))

def corrected(model, cycle):
    # 与原测试冻结模型一致：先校准每个核的绝对打点，再求跨 rank 极值。
    cycle = decimal.Decimal(cycle)
    return cycle + decimal.Decimal(str(model['offset'])) + decimal.Decimal(str(model['rate'])) * (cycle - model['anchor'])

def analyze(case):
    directory = pathlib.Path(case['directory'])
    saved = json.loads(pathlib.Path(case['result']).read_text())
    summary = json.loads((directory/'summary.json').read_text())
    assert saved['revision'] == case['revision'] and saved['directory'] == str(directory)
    assert saved['payload_verified'] and saved['worker_exit_checked'] and saved['queue_alias_verified']
    assert saved['tokens_per_jetty_per_peer'] == case['per_peer'] and saved['tokens_per_wqe'] == 16
    assert saved['jettys_active_per_rank'] == 48 and saved['shared_jetty'] and summary['passed']
    assert summary['warmup'] == 10 and summary['measured'] == 50 and summary['tokens_per_wqe'] == 16
    rows, models = [], []
    for rank in range(4):
        samples = [json.loads(line) for line in (directory/f'rank{rank}.timings.jsonl').read_text().splitlines()]
        model = json.loads((directory/f'rank{rank}.timings.jsonl.clock.json').read_text())
        assert model['rank'] == rank and model['state'] == 2 and model['frequency'] == 1000000000
        assert len(samples) == 60 and [v['round'] for v in samples] == list(range(60))
        assert all(len(v['cores']) == len(v['doorbells']) == 48 and v['shared_jetty'] and v['tokens_per_wqe'] == 16 for v in samples)
        rows.append(samples); models.append(model)
    rounds = []
    with decimal.localcontext() as context:
        context.prec = 40
        for r in range(10, 60):
            assert len({samples[r]['clock_target'] for samples in rows}) == 1
            bells, ends, rank_spans = [], [], []
            for samples, model in zip(rows, models):
                v = samples[r]
                assert v['drain_end'] == max(end for begin, end in v['cores'])
                assert all(begin < bell < end for (begin, end), bell in zip(v['cores'], v['doorbells']))
                local_ends = [corrected(model, end) for begin, end in v['cores']]
                bells.extend(corrected(model, bell) for bell in v['doorbells'])
                ends.extend(local_ends)
                rank_spans.append(max(local_ends)-min(local_ends))
            # 四卡共 192 个发送核：尾 CQE 最早/最晚之差，除以同一轮系统传输窗口。
            duration = max(ends)-min(bells)
            spread = max(ends)-min(ends)
            assert len(ends) == len(bells) == 192 and 0 <= spread < duration
            rounds.append(dict(round=r, cqe_spread_us=float(spread/1000), system_duration_us=float(duration/1000),
                               ratio=float(spread/duration), per_rank_spread_us=[float(v/1000) for v in rank_spans],
                               per_rank_ratio=[float(v/duration) for v in rank_spans]))
    spans = [r['cqe_spread_us'] for r in rounds]; durations = [r['system_duration_us'] for r in rounds]
    assert math.isclose(statistics.mean(durations), case['system_mean_us'], rel_tol=1e-10)
    assert math.isclose(statistics.mean(durations), saved['system_duration_us']['mean'], rel_tol=1e-10)
    return dict(tokens_per_jetty_per_peer=case['per_peer'], tokens_per_wqe=16, jettys_per_rank=48,
                measured=50, cores_per_round=192, revision=case['revision'], directory=str(directory),
                cqe_spread_us=stats(spans), system_duration_us=stats(durations),
                ratio=stats([r['ratio'] for r in rounds]), ratio_of_mean_windows=statistics.mean(spans)/statistics.mean(durations),
                per_rank=[dict(rank=i, device=d, cqe_spread_mean_us=statistics.mean(r['per_rank_spread_us'][i] for r in rounds),
                               ratio_to_system_mean=statistics.mean(r['per_rank_ratio'][i] for r in rounds)) for i,d in enumerate([0,4,8,12])])

if __name__ == '__main__':
    print(json.dumps(dict(metric='cross_rank_all_core_cqe_spread_over_system_doorbell_to_tail_cqe',
                          ratio_formula='per round: (max calibrated core CQE - min calibrated core CQE) / (max calibrated core CQE - min calibrated doorbell); mean over rounds 10..59',
                          read_only=True, cases=[analyze(c) for c in CASES])))
