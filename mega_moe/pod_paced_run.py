#!/usr/bin/env python3
"""部署固定 paced 构建，空闲时一次启动 EP64 的 24 例，保存原始日志和紧凑指标。"""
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
KEY = re.compile(r'^h5120-(512|1024)-write-1-(group32p|flat64p)-p(0|10)us-g(1|2|3|4|6)$')
SPECS = [(bs, mode, prod, g) for bs in (512, 1024) for mode in ('group32p', 'flat64p')
         for prod in (0, 10) for g in ((1,) if prod == 0 else (1, 2, 3, 4, 6))]
EXPECTED = {f'h5120-{bs}-write-1-{mode}-p{prod}us-g{g}' for bs, mode, prod, g in SPECS}


def emit(row):
    print(json.dumps(row, allow_nan=False), flush=True)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def execute(node, client, remote, bootstrap, root):
    argv = ['timeout', '-k', '20', str(TIMEOUT + 30), 'python3',
            remote + '/source/tools/urma_coalesce_bench/run_paced_batch_verified.py',
            '--build', remote + '/sgl-build', '--output', remote + '/results',
            '--node-index', str(node), '--comm-ip', bootstrap, '--port', '49920',
            '--timeout', str(TIMEOUT), '--bs', '512', '1024', '--hiddens', '5120',
            '--direction', 'write', '--packs', '1', '--modes', 'group32p', 'flat64p',
            '--prod-us', '0', '10', '--group-blocks', '1', '2', '3', '4', '6']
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


def collect(client, remote, root):
    for node in range(8):
        report = read(root / f'node{node}/node.json')
        assert report['node'] == node and report['passed'] is True and report['exit'] == [0] * 8
        for rank in range(node * 8, node * 8 + 8):
            text = (root / f'node{node}/rank{rank}.log').read_text(errors='replace')
            assert f'PASS_BATCH rank={rank}' in text
            passed = re.findall(r'URMA_CASE_PASS key=(\S+) rank=' + str(rank) + r'\b', text)
            assert len(passed) == 24 and set(passed) == EXPECTED, (rank, len(passed))
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for name in ('summary.json', 'summary.md'):
            sftp.get(remote + '/results/' + name, str(root / name))
    summary = read(root / 'summary.json')
    assert (summary['world'], summary['warmup'], summary['samples'], summary['direction']) == (64, 10, 10, 'write')
    assert len(summary['cases']) == 24 and {row['key'] for row in summary['cases']} == EXPECTED
    assert len(summary['comparisons']) == 4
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
        assert case['alignment'] == 'sleep_at_same_stream' and case['completion'] == 'batch_tail_fenced'
        assert case['payload_bytes'] == {'clos': 56 * 6 * bs * 10240,
                                         'fullmesh': 7 * 6 * bs * 10240, 'total': 63 * 6 * bs * 10240}
        assert case['pack_histogram'] == [63 * 6 * bs, 0, 0, 0]
        samples = case['rounds_slowest_us']
        assert len(samples) == 10 and all(math.isfinite(v) and v >= last and v > 0 for v in samples)
        total, tail = case['t_total_us'], case['t_tail_us']
        assert math.isclose(total['mean'], statistics.mean(samples))
        assert math.isclose(total['p50'], statistics.median(samples))
        assert math.isclose(tail['mean'], total['mean'] - last, abs_tol=1e-8)
        assert math.isclose(tail['p50'], total['p50'] - last, abs_tol=1e-8)
        rows.append([bs, mode, prod, g, last, total['p50'], total['mean'], total['p99'],
                     tail['p50'], tail['mean'], tail['p99'], case['doorbells_per_rank'],
                     case['clos_bw_gb_s_per_rank']['p50'], case['clos_bw_gb_s_per_rank']['mean']])
    return rows


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--args-file', required=True, type=Path)
    options = read(parser.parse_args().args_file)
    revision, tree = options['revision'], options['tree']
    runner_revision, runner_tree, runner_sha = (options[key] for key in ('runner_revision', 'runner_tree', 'runner_sha256'))
    assert re.fullmatch(r'[0-9a-f]{40}', runner_revision) and re.fullmatch(r'[0-9a-f]{40}', runner_tree)
    assert re.fullmatch(r'[0-9a-f]{64}', runner_sha)
    assert re.fullmatch(r'[0-9a-f]{40}', revision) and re.fullmatch(r'[0-9a-f]{40}', tree)
    root = Path.cwd() / 'urma-bench' / revision / 'pod-paced-run'; root.mkdir(parents=True, exist_ok=True)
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
        remote = '/tmp/mega-moe-ceab9981-paced-run-' + revision[:8]
        stage = 'download_runtime'
        archive = root / 'sgl-runtime.tar.gz'
        with clients[4].open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.get(source + '/sgl-runtime.tar.gz', str(archive))
        assert sha256(archive.read_bytes()).hexdigest() == digest
        stage = 'prepare_runner'
        git_source = root.with_name('pod-paced-build') / 'source-git'
        with (root / 'runner-git.log').open('wb') as log:
            subprocess.run(['git', '-C', str(git_source), 'fetch', '--depth=1', 'origin', runner_revision],
                           stdout=log, stderr=log, check=True, timeout=120)
        actual_tree = subprocess.check_output(['git', '-C', str(git_source), 'rev-parse', runner_revision + '^{tree}'], timeout=15).decode().strip()
        assert actual_tree == runner_tree
        changes = subprocess.check_output(['git', '-C', str(git_source), 'diff', '--name-only', revision, runner_revision], timeout=15).decode().splitlines()
        assert set(changes) == {'tools/urma_coalesce_bench/run_paced_batch.py', 'tools/urma_coalesce_bench/PACED_BATCH_TEST.md'}
        runner = root / 'run_paced_batch_verified.py'
        content = subprocess.check_output(['git', '-C', str(git_source), 'show',
                                          runner_revision + ':tools/urma_coalesce_bench/run_paced_batch.py'], timeout=15)
        assert sha256(content).hexdigest() == runner_sha
        runner.write_bytes(content)
        (root / 'runner-manifest.json').write_text(json.dumps({'operator_revision': revision,
            'runner_revision': runner_revision, 'runner_tree': runner_tree, 'sha256': runner_sha}))
        transport.REMOTE = remote
        stage = 'deploy'
        with ThreadPoolExecutor(max_workers=8) as pool:
            def deploy(client):
                transport.deploy(client, archive, digest)
                target = remote + '/source/tools/urma_coalesce_bench/run_paced_batch_verified.py'
                with client.open_sftp() as sftp:
                    sftp.get_channel().settimeout(45)
                    sftp.put(str(runner), target)
                    with sftp.open(target, 'rb') as stream:
                        assert sha256(stream.read()).hexdigest() == runner_sha
            list(pool.map(deploy, clients))
            (root / 'deploy.json').write_text(json.dumps({'nodes': 8, 'sha256': digest}))
            stage = 'idle_before_launch'
            check_idle(clients, wait_seconds=0)
            with (root / 'launch.json').open('x') as stream:
                json.dump({'revision': revision, 'tree': tree, 'sha256': digest, 'cases': 24,
                           'utc': datetime.now(timezone.utc).isoformat(), 'runner_revision': runner_revision, 'runner_sha256': runner_sha}, stream)
            stage = 'benchmark'
            emit({'stage': stage, 'ranks': 64, 'cases': 24, 'warmup': 10, 'samples': 10,
                  'launches_per_node': 1, 'clock_transport': 'mte', 'revision': revision})
            bootstrap = credentials()[0][0]
            codes = list(pool.map(lambda p: execute(*p, remote, bootstrap, root), enumerate(clients)))
        (root / 'node-exits.json').write_text(json.dumps(codes))
        assert codes == [0] * 8, 'BENCHMARK_NODE_FAILED'
        stage = 'collect'
        rows = collect(clients[0], remote, root)
        result = {'revision': revision, 'runner_revision': runner_revision, 'status': 'PASS', 'passed': len(rows), 'node_exit_codes': codes,
                  'columns': ['bs', 'mode', 'prod_us', 'g', 'last_ready_us', 'total_p50_us', 'total_mean_us',
                              'total_p99_us', 'tail_p50_us', 'tail_mean_us', 'tail_p99_us', 'doorbells_per_rank',
                              'clos_p50_GBps_per_rank', 'clos_mean_GBps_per_rank'], 'rows': rows}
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
