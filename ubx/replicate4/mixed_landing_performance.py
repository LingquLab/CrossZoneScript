"""Measure EP32 mixed payload landing and save timing and traffic evidence in green."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark
import rdma_send_comparison
import retest_two_groups

HOSTS = ("90.90.93.83", "90.90.93.86")
READ_TRAFFIC = """
import json
from pathlib import Path
import sys

output, first = Path(sys.argv[1]), int(sys.argv[2])
policy = tuple(map(int, sys.argv[3:5]))
offloaded = json.loads(sys.argv[5])
direct = json.loads(sys.argv[6])
sender_cores = list(range(16)) + (list(range(28, 40)) if offloaded else [])
stats = dict(rdma_bytes=0, rdma_wqes=0, mirror_bytes=0, mirror_tokens=0,
             single_packets=0, double_packets=0)
for rank in range(first, first + 16):
    directory = output / f'rank{rank}'
    row = json.loads((directory / 'rounds.jsonl').read_text().splitlines()[-1])
    assert (row['single_dual_percent'], row['double_dual_percent']) == policy
    queues = json.loads((directory / 'rdma-queues.json').read_text())
    assert [q['sender_core'] for q in queues] == sender_cores and all(q['error'] == 0 for q in queues)
    if offloaded:
        forwarded = sum(q['payload_wqes'] for q in queues[16:])
        assert forwarded % 60 == 0
        stats['forward_wqes'] = stats.get('forward_wqes', 0) + forwarded // 60
    for key in ('payload_bytes', 'payload_wqes'):
        total = sum(q[key] for q in queues)
        assert total % 60 == 0
        stats[key.replace('payload', 'rdma')] += total // 60
    for key in ('mirror_bytes', 'mirror_tokens', 'single_packets', 'double_packets'):
        stats[key] += row[key]
    if direct is not None:
        assert row['direct_expert_writes'] is direct
        assert row['mirror_tokens'] == (0 if direct else row['forward_tokens'])
        for key in ('forward_tokens', 'cross_group_experts', 'cross_group_bytes'):
            stats[key] = stats.get(key, 0) + row[key]
print(json.dumps(stats))
"""


def timing(stats, metric, field='mean_us'):
    return round(stats[metric]['all'][field], 3)


def run(args):
    destination = Path(args['destination'])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    revision = args['revision']
    policy = args.get('policy', [0, 100])
    assert len(policy) == 2 and all(type(p) is int and 0 <= p <= 100 for p in policy)
    offloaded = args.get('offloaded_forwarding', False)
    direct = args.get('direct_expert_writes')
    verify_landing = policy if args.get('verify_landing') else None
    assert not offloaded or verify_landing is not None
    retest_two_groups.TOOLKIT = '/usr/local/Ascend/cann-9.3.0/set_env.sh'
    gid_indexes = args.get('gid_indexes', {HOSTS[0]: 2, HOSTS[1]: 1})
    run_suffix = args.get('run_suffix', 'mixed-landing')
    results = {}
    with ThreadPoolExecutor(2) as pool:
        for bs in args.get('batch_sizes', [64, 128]):
            assert bs in (64, 128)
            saved = destination / f'replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86' / 'summary.json'
            run_name = f'full-bs{bs}-f50-{run_suffix}'
            default_ports = [32200, 34000, 35500, 37000, 39000] if bs == 64 else [
                33200, 34550, 36050, 38000, 40200,
            ]
            summary = retest_two_groups.main(dict(
                bs=bs, hosts=HOSTS, gid_indexes=gid_indexes,
                revision=revision, ports=args.get('ports', default_ports), idle_wait=args.get('idle_wait', 120),
                run_name=run_name, route_mode='replicate4', route_blocks_per_round=1,
                destination=str(destination), verify_trace_identity=False,
                output_layout='receiver_global_expert_order_v1',
                mode='collect' if saved.is_file() else args.get('mode', 'initial'),
                saved_summary=saved if saved.is_file() else None,
                reuse_staged=args.get('reuse_staged', False), payload_landing=policy,
                cleanup=args.get('cleanup', False), direct_expert_writes=direct,
            ))
            assert summary['passed'] and summary['verified_ranks'] == 32
            assert summary['clock_aligned'] and summary['route_qps_verified'] == 128
            stats = rdma_send_comparison.sender_stats(pool, revision, bs, summary['route_sha256'],
                                                      run_name, verify_landing,
                                                      ordered_landing=args.get('ordered_landing', False), offloaded=offloaded)

            def read_traffic(index):
                command = shlex.join(['python3', '-', str(benchmark.OUTPUT), str(16 * index),
                                      *(str(p) for p in policy), json.dumps(offloaded), json.dumps(direct)])
                return json.loads(benchmark.ssh(
                    HOSTS[index], command, payload=READ_TRAFFIC.encode(), timeout=45,
                    stage=f'BS{bs} traffic accounting',
                ))

            traffic = list(pool.map(read_traffic, range(2)))
            if 'expected_wqes' in args:
                assert sum(item['rdma_wqes'] for item in traffic) == args['expected_wqes'][str(bs)]
            if 'expected_split_qps' in args:
                split_stats = stats.get('split_doorbell_gap')
                split_samples = split_stats['all']['samples'] if split_stats else 0
                assert split_samples == 50 * args['expected_split_qps'][str(bs)]
            landing_evidence = {}
            if verify_landing is not None:
                paired, single, mirrors = stats['landing_counts']
                token_key = 'forward_tokens' if direct is not None else 'mirror_tokens'
                assert mirrors == sum(item[token_key] for item in traffic)
                landing_evidence = dict(dual_group_pairs=paired, pairs_sent_single=single,
                                        verified_priority_batches=stats['verified_priority_batches'])
            if offloaded:
                assert stats['forward_wqes'] == sum(item['forward_wqes'] for item in traffic)
                assert stats['forward_wqes'] == args['expected_forward_wqes'][str(bs)]
                assert stats['verified_priority_batches'] == 0
                landing_evidence.update(forward_wqes=stats['forward_wqes'],
                                        verified_forward_batches=stats['verified_forward_batches'])
            report = dict(summary, sender_timing=stats, traffic_per_round_by_host=traffic,
                          policy=policy, **landing_evidence)
            (saved.parent / 'mixed-landing-performance.json').write_text(
                json.dumps(report, indent=2) + '\n', encoding='utf-8')
            results[bs] = dict(
                core_mean_us=round(summary['core_mean_us'], 3),
                rank_mean_us=timing(stats, 'rank_span'),
                round_rank_max_us=[round(stats['rank_span']['round_max'][key], 3)
                                   for key in ('mean_us', 'p95_us', 'max_us')],
                planning_mean_us=timing(stats, 'planning'),
                relay_planning_mean_us=timing(stats, 'relay_planning'),
                doorbell_to_cq_mean_us=timing(stats, 'doorbell_to_cq'),
                submit_mean_us=timing(stats, 'submit'),
                cq_wait_mean_us=timing(stats, 'cq_wait'),
                first_last_doorbell_mean_us=[timing(stats, name) for name in (
                    'entry_first_doorbell', 'entry_last_doorbell')],
                split_doorbell=([stats['split_doorbell_gap']['all']['samples'],
                    timing(stats, 'split_entry_first_doorbell'), timing(stats, 'split_doorbell_gap')]
                    if 'split_doorbell_gap' in stats else None),
                rdma_tokens=stats['tokens_per_host'],
                traffic=traffic, traces=summary['trace_count'], **landing_evidence,
            )
            if offloaded:
                results[bs]['forward_us'] = {key: timing(stats, key) for key in (
                    'forward_planning', 'forward_submit', 'forward_first_doorbell',
                    'forward_first_relay_load_rank_entry')}
    return dict(revision=revision, clock_aligned=True, ranks=32, warmup=10, measured=50,
                policy=policy, cases=results, green_results=str(destination))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    result = run(json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')))
    print(json.dumps(result, separators=(',', ':')))
