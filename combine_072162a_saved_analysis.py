"""Read the completed run summary only; no SSH, build, or NPU launch."""
from collections import Counter
from pathlib import Path
import argparse
import json
import math
import sys
from combine_ep16_perf_analyze import summarize

REVISION = '072162acc8091eacebc7081e7332d9e5f0fbdb29'
RUN = 'combine-pod3-072162a-bs256-profile-aad584a91946'


def analyze(saved):
    assert saved['status'] == 'PASS' and saved['revision'] == REVISION
    assert saved['run_name'] == RUN and saved['hosts'] == ['7.248.102.59', '7.248.102.61']
    phases = saved['phases']
    assert all(phases[name]['status'] == 'PASS' for name in ('correctness', 'baseline', 'trace'))
    baseline = phases['baseline']
    profiles = sorted((p for node in baseline['nodes'] for p in node['profiles']), key=lambda p:p['rank'])
    assert [p['rank'] for p in profiles] == list(range(16))
    assert baseline['warmup'] == 10 and baseline['measured'] == 50
    assert all(p['status'] == 'PASS' and len(p['samples_us']) == 50 for p in profiles)
    maxima = [max(p['samples_us'][i] for p in profiles) for i in range(50)]
    computed = summarize(maxima)
    for key, value in computed.items():
        assert math.isclose(value, baseline['critical_rank_statistics'][key], rel_tol=1e-10, abs_tol=1e-8)
    winners = Counter()
    tail = []
    for i in sorted(range(50), key=lambda i:maxima[i], reverse=True):
        values = [p['samples_us'][i] for p in profiles]
        leaders = [rank for rank, value in enumerate(values) if value == maxima[i]]
        winners.update(leaders)
        if len(tail) < 5:
            tail.append({'epoch':i+11, 'max_us':maxima[i], 'min_rank_duration_us':min(values),
                         'max_ranks':leaders, 'ranks_above_900us':sum(v>900 for v in values),
                         'ranks_above_1000us':sum(v>1000 for v in values)})
    trace = phases['trace']
    assert trace['ready_stamp_bytes'] == 128 and trace['ready_stamps_checked'] == 3328
    assert trace['trace_record_bytes'] == 384 and trace['retained_trace_records'] == 2560
    histograms = trace['last_ready_rank_counts_by_rank']
    assert sorted(map(int, histograms)) == list(range(16))
    all_ready = Counter()
    for histogram in histograms.values():
        assert sum(histogram.values()) == 80
        all_ready.update(histogram)
    return {'status':'PASS', 'revision':REVISION, 'run_name':RUN, 'read_only':True,
            'npu_launched':False, 'baseline_statistics_recomputed':computed,
            'baseline_maxima_above_us':{str(t):sum(v>t for v in maxima) for t in (500,750,1000,1500,2000)},
            'baseline_critical_rank_counts':dict(sorted(winners.items())), 'baseline_top5':tail,
            'last_ready_observation_counts_all_ranks':dict(sorted(all_ready.items(), key=lambda p:int(p[0]))),
            'last_ready_observations':sum(all_ready.values()),
            'caveat':'Rank durations are paired by epoch, not synchronized start/end timestamps; last Ready is observation order.'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision'] == REVISION
    source = Path('combine-pod3-072162a-performance-summary.json')
    assert source.is_file() and source.stat().st_size < 8*1024**2
    output = analyze(json.loads(source.read_text(encoding='utf-8')))
    text = json.dumps(output, sort_keys=True)
    assert len(text.encode('utf-8')) < 10000
    print(text)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}), file=sys.stderr)
        sys.exit(1)
