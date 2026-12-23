"""只读复算两个已通过批次的门铃离散程度，不启动 NPU 任务。"""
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
            rank_bells, ends = [], []
            for samples, model in zip(rows, models):
                v = samples[r]
                assert v['drain_end'] == max(end for begin, end in v['cores'])
                assert all(begin < bell < end for (begin, end), bell in zip(v['cores'], v['doorbells']))
                rank_bells.append([corrected(model, bell) for bell in v['doorbells']])
                ends.extend(corrected(model, end) for begin, end in v['cores'])
            # 每 rank 内 48 核门铃极差；跨卡另外计算全部门铃极差与各 rank 首次门铃的偏差。
            first = [min(bells) for bells in rank_bells]
            last = [max(bells) for bells in rank_bells]
            all_spread = max(last)-min(first)
            duration = max(ends)-min(first)
            assert 0 <= all_spread < duration
            rounds.append(dict(round=r, per_rank_spread_us=[float((b-a)/1000) for a,b in zip(first,last)],
                               all_core_spread_us=float(all_spread/1000), first_doorbell_skew_us=float((max(first)-min(first))/1000),
                               last_doorbell_skew_us=float((max(last)-min(last))/1000), system_duration_us=float(duration/1000)))
    assert math.isclose(statistics.mean(r['system_duration_us'] for r in rounds), saved['system_duration_us']['mean'], rel_tol=1e-10)
    assert math.isclose(statistics.mean(r['first_doorbell_skew_us'] for r in rounds), saved['start_skew_us']['mean'], rel_tol=1e-10)
    return dict(tokens_per_jetty_per_peer=case['per_peer'], tokens_per_wqe=16, jettys_per_rank=48,
                measured=50, cores_per_rank=48, revision=case['revision'], directory=str(directory),
                per_rank=[dict(rank=i, device=d, doorbell_spread_us=stats([r['per_rank_spread_us'][i] for r in rounds])) for i,d in enumerate([0,4,8,12])],
                all_core_doorbell_spread_us=stats([r['all_core_spread_us'] for r in rounds]),
                rank_first_doorbell_skew_us=stats([r['first_doorbell_skew_us'] for r in rounds]),
                rank_last_doorbell_skew_us=stats([r['last_doorbell_skew_us'] for r in rounds]))

if __name__ == '__main__':
    print(json.dumps(dict(metric='doorbell_spread_within_rank_and_across_ranks',
                          formula='per round within rank: max of 48 calibrated doorbells minus min; statistics over rounds 10..59',
                          read_only=True, cases=[analyze(c) for c in CASES])))
