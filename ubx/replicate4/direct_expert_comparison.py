"""Run matched EP32 mirror and direct expert-slot benchmarks and save both trace sets."""
import argparse
import json
from pathlib import Path

import mixed_landing_performance


def main(args):
    destination = Path(args['destination'])
    assert destination.is_absolute()
    comparisons = {}
    for mode in args.get('modes', ['mirror', 'direct']):
        assert mode in ('mirror', 'direct')
        options = dict(args, destination=str(destination / mode),
                       run_suffix=f'expert-{mode}', direct_expert_writes=mode == 'direct',
                       policy=[0, 80], verify_landing=True, ordered_landing=True,
                       offloaded_forwarding=True, expected_wqes={'64': 1719, '128': 3448},
                       expected_forward_wqes={'64': 342, '128': 690})
        result = mixed_landing_performance.run(options)
        comparisons[mode] = {}
        for bs, case in result['cases'].items():
            comparisons[mode][bs] = dict(
                core=case['core_mean_us'], rank=case['rank_mean_us'],
                round_rank_max=case['round_rank_max_us'], relay_plan=case['relay_planning_mean_us'],
                rdma_cq=case['doorbell_to_cq_mean_us'],
                cross_group_bytes=sum(host['cross_group_bytes'] for host in case['traffic']),
                cross_group_experts=sum(host['cross_group_experts'] for host in case['traffic']),
                mirror_tokens=sum(host['mirror_tokens'] for host in case['traffic']),
                traces=case['traces'], wqes=sum(host['rdma_wqes'] for host in case['traffic']),
            )
    summary = dict(revision=args['revision'], clock_aligned=True, ranks=32, warmup=10, measured=50,
                   cases=comparisons, green_results=str(destination))
    (destination / 'direct-expert-comparison.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, separators=(',', ':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')))
