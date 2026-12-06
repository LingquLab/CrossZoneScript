#!/usr/bin/env python3
"""构建固定瓶颈矩阵版本，仅在 64 卡空闲时单次启动，校验全部用例并返回数值摘要。"""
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
import sys

import pod_hidden5120_merge as transport
from pod_common import credentials
from pod_ep64_mte_read import connect_hosts
from pod_ep64_read import check_idle
from pod_hccl_qualify import ENV
from pod_paced_build import main as build

REVISION = 'fe5f8f8aaa2fbcfab81d14408dbfb0a191347cb2'
TREE = '2ca1ec624330102f21078a5583fed68a678c4848'
TIMEOUT = 3600
QP = ((48, 16), (16, 16), (16, 8))
SPECS = [(six, two, direction, bs, mode, prod, g)
         for six, two in QP for direction in ('read', 'write')
         for bs in (512, 1024) for mode in ('group32p', 'flat64p')
         for prod in (0, 10, 13, 15) for g in ((1,) if prod == 0 else (1, 2, 3, 4, 6))]
EXPECTED = {f'q{six}x{two}-h5120-{bs}-{direction}-1-{mode}-p{prod}us-g{g}':
            (six, two, direction, bs, mode, prod, g)
            for six, two, direction, bs, mode, prod, g in SPECS}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def emit(value):
    text = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':'))
    assert len(text.encode()) < 58000, 'SUMMARY_EXPORT_TOO_LARGE'
    print(text, flush=True)


def execute(node, client, remote, bootstrap, root):
    argv = ['timeout', '-k', '20', str(TIMEOUT + 30), 'python3',
            remote + '/source/tools/urma_coalesce_bench/run_paced_batch.py',
            '--build', remote + '/sgl-build', '--output', remote + '/results',
            '--node-index', str(node), '--comm-ip', bootstrap, '--port', '49940',
            '--timeout', str(TIMEOUT), '--qps', '48:16', '16:16', '16:8',
            '--directions', 'read', 'write', '--bs', '512', '1024',
            '--hiddens', '5120', '--packs', '1', '--modes', 'group32p', 'flat64p',
            '--prod-us', '0', '10', '13', '15', '--group-blocks', '1', '2', '3', '4', '6']
    env = ENV + f'export LD_LIBRARY_PATH="{remote}/install-off/lib:${{LD_LIBRARY_PATH:-}}"; '
    env += 'export TILEXR_UDMA_ATTACH_EXISTING_RA=1 TILEXR_CLOCK_TRANSPORT=mte TILEXR_WRITE_FP8_SCALE=0; '
    shell = (env + 'mkdir ' + shlex.quote(remote + '/launch-once') + ' || exit 73\n'
             + 'exec ' + shlex.join(argv) + ' >' + shlex.quote(remote + f'/node{node}.stdout')
             + ' 2>' + shlex.quote(remote + f'/node{node}.stderr'))
    stdin, out, err = client.exec_command('bash -c ' + shlex.quote(shell), timeout=TIMEOUT + 70)
    stdin.close()
    raw, errors = out.read(), err.read()
    code = out.channel.recv_exit_status()
    folder = root / f'node{node}'
    folder.mkdir(exist_ok=True)
    (folder / 'launcher.stdout').write_bytes(raw)
    (folder / 'launcher.stderr').write_bytes(errors)
    (folder / 'exit.json').write_text(json.dumps({'exit_code': code}))
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        names = [(f'node{node}.stdout', 'runner.stdout'), (f'node{node}.stderr', 'runner.stderr'),
                 (f'results/node{node}.json', 'node.json')]
        names += [(f'results/rank{rank}.log', f'rank{rank}.log') for rank in range(node * 8, node * 8 + 8)]
        for source, target in names:
            try:
                sftp.get(remote + '/' + source, str(folder / target))
            except FileNotFoundError:
                pass
    return code


def collect(client, remote, root):
    for node in range(8):
        report = read(root / f'node{node}/node.json')
        assert report['node'] == node and report['passed'] is True and report['exit'] == [0] * 8
        for rank in range(node * 8, node * 8 + 8):
            text = (root / f'node{node}/rank{rank}.log').read_text(errors='replace')
            assert f'PASS_BATCH rank={rank}' in text
            passed = re.findall(r'URMA_CASE_PASS key=(\S+) rank=' + str(rank) + r'\b', text)
            assert len(passed) == len(EXPECTED) and set(passed) == set(EXPECTED), (rank, len(passed))
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for name in ('summary.json', 'summary.md'):
            sftp.get(remote + '/results/' + name, str(root / name))
    summary = read(root / 'summary.json')
    assert summary['world'] == 64 and summary['warmup'] == 10 and summary['samples'] == 10
    assert summary['single_process'] is True and summary['domain_qp_ratio'] == '48+16'
    assert len(summary['cases']) == 384 and {c['key'] for c in summary['cases']} == set(EXPECTED)
    rows = []
    for case in summary['cases']:
        six, two, direction, bs, mode, prod, g = EXPECTED[case['key']]
        row_bytes = 5280 if direction == 'read' else 10240
        last = (6 * (bs // 256) - 1) * prod
        meta, pacing, payload = case['meta'], case['pacing'], case['payload_bytes']
        assert meta['row_bytes'] == row_bytes
        assert pacing['prod_us'] == prod and pacing['group_blocks'] == g
        assert case['t_last_ready_us'] == last
        assert payload['clos'] == 56 * 6 * bs * row_bytes
        assert payload['fullmesh'] == 7 * 6 * bs * row_bytes
        assert math.isclose(payload['clos_six_pct'], 75.0, abs_tol=1e-8)
        assert math.isclose(payload['clos_two_pct'], 25.0, abs_tol=1e-8)
        samples = case['rounds_slowest_us']
        assert len(samples) == 10 and all(math.isfinite(v) and v > 0 for v in samples)
        total, tail = case['t_total_us'], case['t_tail_us']
        assert math.isclose(total['mean'], statistics.mean(samples), abs_tol=1e-6)
        assert math.isclose(total['p50'], statistics.median(samples), abs_tol=1e-6)
        assert math.isclose(tail['mean'], total['mean'] - last, abs_tol=1e-6)
        assert math.isclose(tail['p50'], total['p50'] - last, abs_tol=1e-6)
        assert case['alignment'] == 'sleep_at_same_stream' and case['completion'] == 'batch_tail_fenced'
        rows.append([f'{six}+{two}', direction, bs, mode, prod, g, last,
                     *[round(v, 4) for v in (total['p50'], total['mean'], total['p99'], tail['p50'],
                        case['clos_bw_gb_s_per_rank']['p50'], case['clos_bw_gb_s_per_rank']['mean'],
                        case['doorbells_per_rank'], payload['clos_six_pct'], payload['clos_two_pct'])]])
    result = {'revision': REVISION, 'tree': TREE, 'status': 'PASS', 'passed': 384,
              'node_exit_codes': [0] * 8, 'launches_per_rank': 1,
              'timing_method': 'acl_event_kernel_span_local_pacing',
              'files_retained': ['summary.md', 'summary.json', 'node0/rank0.log'],
              'columns': ['qps', 'direction', 'bs', 'mode', 'prod_us', 'g', 'last_ready_us',
                          'total_p50_us', 'total_mean_us', 'total_p99_us', 'tail_p50_us',
                          'clos_p50_GBps_per_rank', 'clos_mean_GBps_per_rank', 'doorbells_per_rank',
                          'clos_six_pct', 'clos_two_pct'], 'rows': rows}
    (root / 'verified-summary.json').write_text(json.dumps(result))
    emit(result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = read(parser.parse_args().args_file)
    assert options['revision'] == REVISION and options['tree'] == TREE
    assert options['branch'] == 'codex/urma-paced-batch-bench'
    logging.disable(logging.CRITICAL)
    previous = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(previous / 'urma-bench/ssh-deps'))
    root = Path.cwd() / 'urma-bench' / REVISION / 'pod-paced-bottleneck'
    root.mkdir(parents=True, exist_ok=True)
    assert not (root / 'launch.json').exists(), 'ALREADY_LAUNCHED_INSPECT_RECEIPT'
    connected = {}
    stage = 'idle_before_build'
    try:
        clients = connect_hosts(connected)
        check_idle(clients, wait_seconds=0)
        for client in connected.values():
            client.close()
        connected.clear()
        stage = 'build'
        if build() != 0:
            return 3
        build_report = read(root.with_name('pod-paced-build') / 'host0-build.stdout.json')
        assert build_report['status'] == 'PASS' and build_report['revision'] == REVISION and build_report['tree'] == TREE
        digest = build_report['builds'][0]['archive_sha256']
        stage = 'connect'
        clients = connect_hosts(connected)
        stage = 'download_runtime'
        source = '/tmp/mega-moe-ceab9981-paced-build-' + REVISION[:8]
        remote = '/tmp/mega-moe-ceab9981-bottleneck-' + REVISION[:8]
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
                json.dump({'revision': REVISION, 'tree': TREE, 'sha256': digest, 'cases': 384,
                           'utc': datetime.now(timezone.utc).isoformat(), 'launches_per_rank': 1}, stream)
            stage = 'benchmark'
            emit({'stage': stage, 'revision': REVISION, 'cases': 384, 'warmup': 10, 'samples': 10,
                  'ranks': 64, 'launches_per_rank': 1})
            bootstrap = credentials()[0][0]
            codes = list(pool.map(lambda p: execute(*p, remote, bootstrap, root), enumerate(clients)))
        (root / 'node-exits.json').write_text(json.dumps(codes))
        assert codes == [0] * 8, 'BENCHMARK_NODE_FAILED'
        stage = 'collect'
        collect(clients[0], remote, root)
        return 0
    except Exception as error:
        failure = {'stage': stage, 'error_type': type(error).__name__, 'revision': REVISION}
        (root / 'failure.json').write_text(json.dumps(failure))
        emit(failure)
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
