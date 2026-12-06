#!/usr/bin/env python3
"""固定版本运行三组混合 Dispatch 实验，构建和启动前检查空闲并保留全部实机报告。"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import math
from pathlib import Path
import re
import shlex
import sys

import pod_hidden5120_merge as transport
from pod_common import credentials
from pod_deploy_build import main as build
from pod_ep64_mte_read import connect_hosts
from pod_ep64_read import check_idle
from pod_hccl_qualify import ENV

REVISION = '111a390ef079c3edca2204824e84a4349a012546'
TREE = '48fe4fd09e1bfbfaeb21c10d09e71886de566d04'
BRANCH = 'codex/urma-mte-hybrid-dispatch'
TIMEOUT = 3600
MODES = ('ratio', 'early_base', 'early_urma_so', 'early_mte', 'daf_urma_all', 'daf_hybrid')
METRICS = ('t_total_us', 't_pack_us', 't_urma_db_us', 't_mte_us', 't_urma_cq_us', 't_send_us',
           't_early_ready_us', 't_flag_ready_us', 't_unpack_us', 't_e2e_us')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def emit(value):
    text = json.dumps(value, allow_nan=False, separators=(',', ':'))
    assert len(text.encode()) < 58000, 'SUMMARY_EXPORT_TOO_LARGE'
    print(text, flush=True)


def expected_cases():
    result = set()
    for bs in (32, 64, 128, 256, 512):
        for pause in (0, 2, 4):
            def key(exp, mode, split, suffix=''):
                core = 'shared32' if split == 0 else 'split32p16'
                return f'{exp}-{mode}-bs{bs}-p{pause}us-{core}{suffix}'
            for pct in (0, 10, 20, 25, 30, 50, 75, 100):
                for split in ((0,) if pct == 0 else (0, 16)):
                    result.add(key('exp1', 'ratio', split, f'-m{pct}'))
            result.add(key('exp2', 'early_base', 0, '-k1'))
            for k in (1, 2):
                result.add(key('exp2', 'early_urma_so', 0, f'-k{k}'))
                for split in (0, 16):
                    result.add(key('exp2', 'early_mte', split, f'-k{k}'))
            result.add(key('exp3', 'daf_urma_all', 0))
            for split in (0, 16):
                result.add(key('exp3', 'daf_hybrid', split))
    assert len(result) == 375
    return result


def execute(node, client, remote, bootstrap, root):
    argv = ['timeout', '-k', '20', str(TIMEOUT + 30), 'python3',
            remote + '/source/tools/urma_coalesce_bench/run_hybrid_dispatch.py',
            '--build', remote + '/sgl-build', '--output', remote + '/results',
            '--node-index', str(node), '--comm-ip', bootstrap, '--port', '49960',
            '--timeout', str(TIMEOUT), '--exp', 'all', '--bs', '32', '64', '128', '256', '512',
            '--pause-us', '0', '2', '4', '--core-modes', 'shared', 'split',
            '--mem-pcts', '0', '10', '20', '25', '30', '50', '75', '100',
            '--early-k', '1', '2', '--warmup', '10', '--samples', '10']
    env = ENV + f'export LD_LIBRARY_PATH="{remote}/install-off/lib:${{LD_LIBRARY_PATH:-}}"; '
    env += 'export TILEXR_UDMA_ATTACH_EXISTING_RA=1 TILEXR_CLOCK_TRANSPORT=mte; '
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
    expected = expected_cases()
    for node in range(8):
        report = read(root / f'node{node}/node.json')
        assert report['node'] == node and report['passed'] is True and report['exit'] == [0] * 8
        for rank in range(node * 8, node * 8 + 8):
            text = (root / f'node{node}/rank{rank}.log').read_text(errors='replace')
            assert f'PASS_HYBRID rank={rank}' in text, rank
    rank0 = (root / 'node0/rank0.log').read_text(errors='replace')
    passed = re.findall(r'URMA_HYBRID_CASE_PASS key=(\S+)', rank0)
    assert len(passed) == 375 and set(passed) == expected
    for line in rank0.splitlines():
        if line.startswith('URMA_HYBRID_SAMPLE '):
            values = json.loads(line.removeprefix('URMA_HYBRID_SAMPLE '))
            assert len(values) == 10 and all(math.isfinite(v) and v >= 0 for v in values)
    assert rank0.count('URMA_HYBRID_SAMPLE ') == 3750
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for name in ('summary.json', 'summary.md'):
            sftp.get(remote + '/results/' + name, str(root / name))
    summary = read(root / 'summary.json')
    assert (summary['world'], summary['warmup'], summary['samples'], summary['qp_layout'], summary['exp']) == (64, 10, 10, '24+8+7', 'all')
    assert len(summary['cases']) == 375 and {c['key'] for c in summary['cases']} == expected
    rows = []
    counts = Counter()
    for case in summary['cases']:
        counts[case['exp']] += 1
        metrics = case['metrics']
        assert set(metrics) == set(METRICS)
        assert case['hidden'] == 5120 and case['cycles_per_second'] > 0
        assert case['last_ready_us'] == (6 * ((case['bs'] + 255) // 256) - 1) * case['pause_us']
        assert case['effective_bytes'] == 63 * 6 * case['bs'] * 5280
        for values in metrics.values():
            assert all(math.isfinite(v) and v >= 0 for v in values.values())
        assert metrics['t_total_us']['mean'] > 0
        rows.append([MODES.index(case['mode']), case['bs'], case['pause_us'],
                     case['split_mte_cores'], case['mem_pct'], case['early_k'],
                     *[round(v, 3) for v in (
                         metrics['t_total_us']['p50'], metrics['t_total_us']['mean'],
                         metrics['t_total_us']['p99'], case['effective_bw_gb_s_per_rank']['mean'],
                         metrics['t_pack_us']['mean'], metrics['t_urma_db_us']['mean'],
                         metrics['t_mte_us']['mean'], metrics['t_urma_cq_us']['mean'],
                         metrics['t_early_ready_us']['mean'], metrics['t_flag_ready_us']['mean'],
                         metrics['t_unpack_us']['mean'], metrics['t_e2e_us']['mean'],
                         case['clos_six_pct'], case['clos_two_pct'], case['mem_share_pct'])]])
    assert counts == {'exp1': 225, 'exp2': 105, 'exp3': 45}
    result = {'revision': REVISION, 'tree': TREE, 'status': 'PASS', 'passed': 375,
              'cases_by_exp': dict(counts), 'node_exit_codes': [0] * 8, 'launches_per_rank': 1,
              'modes': dict(enumerate(MODES)),
              'validation_scope': 'full payload and Exp3 flags at warmup end; notification/flag checks each round',
              'timing_scope': 'per-metric maximum across ranks; differences of these maxima are not paired paths',
              'early_base_scope': 'notification after all data, not first K experts',
              'retained_output': str(root), 'columns': [
                  'mode', 'bs', 'pause_us', 'split_mte_cores', 'mem_pct', 'early_k',
                  'total_p50_us', 'total_mean_us', 'total_p99_us', 'effective_mean_GBps_per_rank',
                  'pack_mean_us', 'urma_db_mean_us', 'mte_mean_us', 'urma_cq_mean_us',
                  'early_ready_mean_us', 'flag_ready_mean_us', 'unpack_mean_us', 'e2e_mean_us',
                  'clos_six_pct', 'clos_two_pct', 'mem_share_pct'], 'rows': rows}
    (root / 'verified-summary.json').write_text(json.dumps(result))
    emit(result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = read(parser.parse_args().args_file)
    assert (options['revision'], options['tree'], options['branch']) == (REVISION, TREE, BRANCH)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    root = Path.cwd() / 'urma-bench' / REVISION / 'pod-hybrid-dispatch'
    root.mkdir(parents=True, exist_ok=True)
    assert not (root / 'launch.json').exists(), 'ALREADY_LAUNCHED_INSPECT_RECEIPT'
    connected = {}
    stage = 'idle_before_build'
    try:
        clients = connect_hosts(connected)
        check_idle(clients, wait_seconds=0)
        stage = 'build'
        dependencies = Path.cwd() / 'urma-bench/6e11dd554e18b42da60a7a94c57da415d38a03e1/pod-hidden5120-merge/source-git'
        code = build(connected_client=clients[4], revision=REVISION, tree=TREE, branch=BRANCH,
                     remote='/tmp/mega-moe-ceab9981-hybrid-build-' + REVISION[:8],
                     root=root.with_name('pod-hybrid-build'), build_kind='hybrid', dependency_source=dependencies)
        if code != 0:
            return code
        built = read(root.with_name('pod-hybrid-build') / 'host0-build.stdout.json')
        assert built['status'] == 'PASS' and built['revision'] == REVISION and built['tree'] == TREE
        digest = built['builds'][0]['archive_sha256']
        stage = 'download_runtime'
        archive = root / 'sgl-runtime.tar.gz'
        with clients[4].open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.get('/tmp/mega-moe-ceab9981-hybrid-build-' + REVISION[:8] + '/sgl-runtime.tar.gz', str(archive))
        assert sha256(archive.read_bytes()).hexdigest() == digest
        remote = '/tmp/mega-moe-ceab9981-hybrid-run-' + REVISION[:8]
        transport.REMOTE = remote
        stage = 'deploy'
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda client: transport.deploy(client, archive, digest), clients))
            (root / 'deploy.json').write_text(json.dumps({'nodes': 8, 'sha256': digest}))
            stage = 'idle_before_launch'
            check_idle(clients, wait_seconds=0)
            with (root / 'launch.json').open('x') as stream:
                json.dump({'revision': REVISION, 'tree': TREE, 'sha256': digest, 'cases': 375,
                           'utc': datetime.now(timezone.utc).isoformat(), 'launches_per_rank': 1}, stream)
            stage = 'benchmark'
            emit({'stage': stage, 'revision': REVISION, 'cases': 375, 'warmup': 10, 'samples': 10,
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
        errors = []
        for node in range(8):
            for path in sorted((root / f'node{node}').glob('rank*.log')):
                selected = [s[:350] for s in path.read_text(errors='replace').splitlines()
                            if re.search(r'^FAIL|^ERROR|error:|RuntimeError:', s)]
                if selected:
                    errors.append({'node': node, 'log': path.name, 'errors': selected[:2]})
        failure['rank_failures'] = errors[:8]
        (root / 'failure.json').write_text(json.dumps(failure))
        emit(failure)
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
