#!/usr/bin/env python3
"""空闲检查通过才启动 36 项预写矩阵，或单独启动六块分项诊断。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import math
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import sys

import pod_hidden5120_merge as transport
from pod_common import credentials
from pod_ep64_mte_read import connect_hosts
from pod_ep64_read import check_idle
from pod_hccl_qualify import ENV

TIMEOUT = 1200
KEY = re.compile(r'^h5120-(256|512|1024)-write-1-(group32p|flat64p)-p(0|10)us-g(1|2|3|4|6)$')
SPECS = [(bs, mode, prod, g) for bs in (256, 512, 1024) for mode in ('group32p', 'flat64p')
         for prod in (0, 10) for g in ((1,) if prod == 0 else (1, 2, 3, 4, 6))]
EXPECTED = {f'h5120-{bs}-write-1-{mode}-p{prod}us-g{g}' for bs, mode, prod, g in SPECS}


def emit(row):
    print(json.dumps(row, allow_nan=False), flush=True)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def execute(node, client, remote, bootstrap, root, diagnostic):
    argv = ['timeout', '-k', '20', str(TIMEOUT + 30), 'python3',
            remote + '/source/tools/urma_coalesce_bench/run_paced_batch.py',
            '--build', remote + '/sgl-build', '--output', remote + '/results',
            '--node-index', str(node), '--comm-ip', bootstrap, '--port', '49920',
            '--timeout', str(TIMEOUT), '--bs', '256', '512', '1024', '--hiddens', '5120',
            '--direction', 'write', '--packs', '1', '--modes', 'group32p', 'flat64p',
            '--prod-us', '0', '10', '--group-blocks', '1', '2', '3', '4', '6']
    if diagnostic:
        argv.append('--diagnostic-single-batch')
    env = ENV + f'export LD_LIBRARY_PATH="{remote}/install-off/lib:${{LD_LIBRARY_PATH:-}}"; ' + (
        'export TILEXR_UDMA_ATTACH_EXISTING_RA=1 TILEXR_CLOCK_TRANSPORT=mte TILEXR_WRITE_FP8_SCALE=0; ')
    shell = (env + 'mkdir ' + shlex.quote(remote + '/launch-once') + ' || exit 73\n'
             + 'exec ' + shlex.join(argv) + ' >' + shlex.quote(remote + f'/node{node}.stdout')
             + ' 2>' + shlex.quote(remote + f'/node{node}.stderr'))
    stdin, out, err = client.exec_command('bash -c ' + shlex.quote(shell), timeout=TIMEOUT + 70)
    stdin.close()
    raw, errors = out.read(), err.read()
    code = out.channel.recv_exit_status()
    (root / f'node{node}-launcher.stdout').write_bytes(raw)
    (root / f'node{node}-launcher.stderr').write_bytes(errors)
    folder = root / f'node{node}'; folder.mkdir(exist_ok=True)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for source, target in ((f'node{node}.stdout', 'runner.stdout'), (f'node{node}.stderr', 'runner.stderr'),
                               (f'results/node{node}.json', 'node.json')):
            try: sftp.get(remote + '/' + source, str(folder / target))
            except FileNotFoundError: pass
        for rank in range(node * 8, node * 8 + 8):
            try: sftp.get(remote + f'/results/rank{rank}.log', str(folder / f'rank{rank}.log'))
            except FileNotFoundError: pass
    (root / f'node{node}-exit.json').write_text(json.dumps({'exit_code': code}))
    return code


def collect(client, remote, root, diagnostic, expected):
    for node in range(8):
        report = read(root / f'node{node}/node.json')
        assert report['node'] == node and report['passed'] is True and report['exit'] == [0] * 8
        for rank in range(node * 8, node * 8 + 8):
            text = (root / f'node{node}/rank{rank}.log').read_text(errors='replace')
            assert f'PASS_BATCH rank={rank}' in text
            passed = re.findall(r'URMA_CASE_PASS key=(\S+) rank=' + str(rank) + r'\b', text)
            assert len(passed) == len(expected) and set(passed) == expected, (rank, len(passed))
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for name in ('summary.json', 'summary.md'):
            sftp.get(remote + '/results/' + name, str(root / name))
    summary = read(root / 'summary.json')
    assert (summary['world'], summary['warmup'], summary['samples'], summary['direction']) == (64, 10, 10, 'write')
    assert len(summary['cases']) == len(expected) and {row['key'] for row in summary['cases']} == expected
    if diagnostic:
        case = summary['cases'][0]
        assert case['diagnostic'] is True and case['pacing']['prebuilt_wqe'] is False
        assert len(case['stages']) == 6 and not summary['comparisons']
        for stage in case['stages']:
            rounds = stage['rounds_critical']
            assert len(rounds) == 10
            for row in rounds:
                assert math.isclose(row['total_us'], sum(row[k] for k in
                    ('mte2_us', 'wqe_build_us', 'sq_mte3_us', 'doorbell_us', 'cq_wait_us')), abs_tol=1e-6)
                assert row['doorbells'] > 0 and row['cqes'] > 0
        return case['stages']
    assert len(summary['comparisons']) == 6
    rows = []
    for case in summary['cases']:
        match = KEY.fullmatch(case['key']); assert match
        bs, mode, prod, g = match.groups(); bs, prod, g = int(bs), int(prod), int(g)
        pacing = case['pacing']; last = (6 * (bs // 256) - 1) * prod
        assert pacing['prod_us'] == prod and pacing['group_blocks'] == g
        assert pacing['total_blocks'] == 6 * (bs // 256) and case['t_last_ready_us'] == last
        assert pacing['last_ready_us'] == last and pacing['prebuilt_wqe'] is True
        assert pacing['cycles_per_second'] > 0 and pacing['prod_cycles'] == (
            prod * pacing['cycles_per_second'] + 500000) // 1000000
        assert case['alignment'] == 'sleep_at_same_stream' and case['completion'] == 'phase_tail_fenced'
        assert case['payload_bytes'] == {'clos': 56 * 6 * bs * 10240,
                                         'fullmesh': 7 * 6 * bs * 10240, 'total': 63 * 6 * bs * 10240}
        assert case['pack_histogram'] == [63 * 6 * bs, 0, 0, 0]
        assert case['timing_method'] == 'device_common_production_epoch'
        assert len(case['rounds_rank_metrics']) == 10
        for ranks in case['rounds_rank_metrics']:
            assert len(ranks) == 64 and all(r['prepare_us'] > 0 and r['cqes'] > 0 for r in ranks)
        samples = case['rounds_slowest_us']
        assert len(samples) == 10 and all(math.isfinite(v) and v >= last and v > 0 for v in samples)
        total, tail = case['t_total_us'], case['t_tail_us']
        assert math.isclose(total['mean'], statistics.mean(samples))
        assert math.isclose(total['p50'], statistics.median(samples))
        assert math.isclose(tail['mean'], total['mean'] - last, abs_tol=0.02)
        assert math.isclose(tail['p50'], total['p50'] - last, abs_tol=0.02)
        rows.append([bs, mode, prod, g, last, total['p50'], total['mean'], total['p99'],
                     tail['p50'], tail['mean'], tail['p99'], case['doorbells_per_rank'],
                     case['clos_bw_gb_s_per_rank']['p50'], case['clos_bw_gb_s_per_rank']['mean'], case['prepare_slowest_us']['mean'],
                     case['critical_rank_metrics']['critical_core_cq_us']['mean'],
                     case['critical_rank_metrics']['last_ready_to_last_db_us']['mean'],
                     case['critical_rank_metrics']['last_db_to_done_us']['mean']])
    return rows


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--args-file', required=True, type=Path)
    options = read(parser.parse_args().args_file)
    revision, tree = options['revision'], options['tree']
    diagnostic = options.get('diagnostic', False)
    assert isinstance(diagnostic, bool)
    expected = {'h5120-256-write-1-flat64p-p0us-g1'} if diagnostic else EXPECTED
    label = 'pod-paced-blocks' if diagnostic else 'pod-paced-prebuilt'
    assert re.fullmatch(r'[0-9a-f]{40}', revision) and re.fullmatch(r'[0-9a-f]{40}', tree)
    root = Path.cwd() / 'urma-bench' / revision / label; root.mkdir(parents=True, exist_ok=True)
    assert not (root / 'launch.json').exists(), 'ALREADY_LAUNCHED_INSPECT_RECEIPT'
    build = read(root.with_name('pod-paced-build') / 'host0-build.stdout.json')
    assert build['status'] == 'PASS' and build['revision'] == revision and build['tree'] == tree
    digest = build['builds'][0]['archive_sha256']
    logging.disable(logging.CRITICAL)
    previous = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(previous / 'urma-bench/ssh-deps'))
    connected = {}; stage = 'connect'
    try:
        clients = connect_hosts(connected)
        source = '/tmp/mega-moe-ceab9981-paced-build-' + revision[:8]
        remote = '/tmp/mega-moe-ceab9981-' + label + '-' + revision[:8]
        stage = 'download_runtime'
        archive = root / 'sgl-runtime.tar.gz'
        with clients[4].open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.get(source + '/sgl-runtime.tar.gz', str(archive))
        assert sha256(archive.read_bytes()).hexdigest() == digest
        transport.REMOTE = remote
        stage = 'deploy'
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda client: transport.deploy(client, archive, digest), clients))
            (root / 'deploy.json').write_text(json.dumps({'nodes': 8, 'sha256': digest}))
            stage = 'idle_before_launch'
            check_idle(clients, wait_seconds=0)
            with (root / 'launch.json').open('x') as stream:
                json.dump({'revision': revision, 'tree': tree, 'sha256': digest, 'cases': len(expected),
                           'utc': datetime.now(timezone.utc).isoformat(), 'diagnostic': diagnostic}, stream)
            stage = 'benchmark'
            emit({'stage': stage, 'ranks': 64, 'cases': len(expected), 'warmup': 10, 'samples': 10,
                  'launches_per_node': 1, 'clock_transport': 'mte', 'revision': revision})
            bootstrap = credentials()[0][0]
            codes = list(pool.map(lambda p: execute(*p, remote, bootstrap, root, diagnostic), enumerate(clients)))
        (root / 'node-exits.json').write_text(json.dumps(codes))
        assert codes == [0] * 8, 'BENCHMARK_NODE_FAILED'
        stage = 'collect'
        rows = collect(clients[0], remote, root, diagnostic, expected)
        result = {'revision': revision, 'diagnostic': diagnostic, 'status': 'PASS', 'passed': len(expected), 'node_exit_codes': codes,
                  'columns': ['bs', 'mode', 'prod_us', 'g', 'last_ready_us', 'total_p50_us', 'total_mean_us',
                              'total_p99_us', 'tail_p50_us', 'tail_mean_us', 'tail_p99_us', 'doorbells_per_rank',
                              'clos_p50_GBps_per_rank', 'clos_mean_GBps_per_rank', 'prepare_mean_us', 'critical_core_cq_mean_us',
                              'last_ready_to_last_db_mean_us', 'last_db_to_done_mean_us'], 'rows': rows}
        if diagnostic:
            result.pop('columns')
            result['stages'] = result.pop('rows')
        (root / 'verified-summary.json').write_text(json.dumps(result))
        emit(result)
        return 0
    except Exception as error:
        failure = {'stage': stage, 'error_type': type(error).__name__, 'revision': revision}
        (root / 'failure.json').write_text(json.dumps(failure)); emit(failure)
        return 2
    finally:
        for client in connected.values(): client.close()


if __name__ == '__main__':
    raise SystemExit(main())
