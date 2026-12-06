#!/usr/bin/env python3
"""构建短时测试版本，最多监控五分钟，按三分钟预算运行一段并保存已完成范围。"""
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

REVISION = '1399cabeab80fb4444c0c42cdcba2657da1180b5'
TREE = '0efe40de634b134c233d98fe2b2063bea5d5bf1a'
BRANCH = 'codex/urma-mte-hybrid-bounded'
TIMEOUT = 300
SKIP_CASES = 0
BUDGET_SECONDS = 180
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
    result = []
    for exp in ('exp1', 'exp2', 'exp3'):
        for bs in (32, 64, 128, 256, 512):
            for pause in (0, 2, 4):
                def key(mode, split, suffix=''):
                    core = 'shared32' if split == 0 else 'split32p16'
                    return f'{exp}-{mode}-bs{bs}-p{pause}us-{core}{suffix}'
                if exp == 'exp1':
                    for pct in (0, 10, 20, 25, 30, 50, 75, 100):
                        for split in ((0,) if pct == 0 else (0, 16)):
                            result.append(key('ratio', split, f'-m{pct}'))
                elif exp == 'exp2':
                    result.append(key('early_base', 0, '-k1'))
                    for k in (1, 2):
                        result.append(key('early_urma_so', 0, f'-k{k}'))
                        for split in (0, 16):
                            result.append(key('early_mte', split, f'-k{k}'))
                else:
                    result.append(key('daf_urma_all', 0))
                    for split in (0, 16):
                        result.append(key('daf_hybrid', split))
    assert len(result) == len(set(result)) == 375
    return result


def execute(node, client, remote, bootstrap, root):
    argv = ['timeout', '-k', '20', str(TIMEOUT + 30), 'python3',
            remote + '/source/tools/urma_coalesce_bench/run_hybrid_dispatch.py',
            '--build', remote + '/sgl-build', '--output', remote + '/results',
            '--node-index', str(node), '--comm-ip', bootstrap, '--port', '49960',
            '--timeout', str(TIMEOUT), '--exp', 'all', '--bs', '32', '64', '128', '256', '512',
            '--pause-us', '0', '2', '4', '--core-modes', 'shared', 'split',
            '--mem-pcts', '0', '10', '20', '25', '30', '50', '75', '100',
            '--early-k', '1', '2', '--warmup', '10', '--samples', '10',
            '--budget-seconds', str(BUDGET_SECONDS), '--skip-cases', str(SKIP_CASES)]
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
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for name in ('summary.json', 'summary.md'):
            sftp.get(remote + '/results/' + name, str(root / name))
    summary = read(root / 'summary.json')
    end = summary['run_end']
    done = end['completed_cases']
    assert end['budget_seconds'] == BUDGET_SECONDS and end['skipped_cases'] == SKIP_CASES
    assert end['planned_cases'] == 375 and 0 < done <= 375 - SKIP_CASES
    assert end['budget_exhausted'] == (SKIP_CASES + done < 375)
    expected = set(expected_cases()[SKIP_CASES:SKIP_CASES + done])
    for node in range(8):
        report = read(root / f'node{node}/node.json')
        assert report['node'] == node and report['passed'] is True and report['exit'] == [0] * 8
        assert report['completed_cases'] == done and report['skip_cases'] == SKIP_CASES
        for rank in range(node * 8, node * 8 + 8):
            text = (root / f'node{node}/rank{rank}.log').read_text(errors='replace')
            assert re.search(rf'^PASS_HYBRID rank={rank} cases={done}\b', text, re.M), rank
    rank0 = (root / 'node0/rank0.log').read_text(errors='replace')
    passed = re.findall(r'URMA_HYBRID_CASE_PASS key=(\S+)', rank0)
    assert len(passed) == done and set(passed) == expected
    for line in rank0.splitlines():
        if line.startswith('URMA_HYBRID_SAMPLE '):
            values = json.loads(line.removeprefix('URMA_HYBRID_SAMPLE '))
            assert len(values) == 10 and all(math.isfinite(v) and v >= 0 for v in values)
    assert rank0.count('URMA_HYBRID_SAMPLE ') == done * 10
    assert (summary['world'], summary['warmup'], summary['samples'], summary['qp_layout'], summary['exp']) == (64, 10, 10, '24+8+7', 'all')
    assert len(summary['cases']) == done and {c['key'] for c in summary['cases']} == expected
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
    result = {'revision': REVISION, 'tree': TREE, 'status': 'PASS', 'passed': done, 'planned_cases': 375,
              'matrix_complete': SKIP_CASES + done == 375, 'run_end': end,
              'cases_by_exp': dict(counts), 'node_exit_codes': [0] * 8, 'launches_per_rank': 1,
              'modes': dict(enumerate(MODES)),
              'validation_scope': 'full payload and Exp3 flags at warmup and measured end; notification/flag checks each round',
              'timing_scope': 'per-metric maximum across ranks; differences of these maxima are not paired paths',
              'early_base_scope': 'notification after all data, not first K experts',
              'retained_output': str(root), 'columns': [
                  'mode', 'bs', 'pause_us', 'split_mte_cores', 'mem_pct', 'early_k',
                  'total_p50_us', 'total_mean_us', 'total_p99_us', 'effective_mean_GBps_per_rank',
                  'pack_mean_us', 'urma_db_mean_us', 'mte_mean_us', 'urma_cq_mean_us',
                  'early_ready_mean_us', 'flag_ready_mean_us', 'unpack_mean_us', 'e2e_mean_us',
                  'clos_six_pct', 'clos_two_pct', 'mem_share_pct'], 'rows': rows}
    (root / 'checkpoint.json').write_text(json.dumps({
        'revision': REVISION, 'tree': TREE, 'completed_prefix': SKIP_CASES + done,
        'planned_cases': 375, 'passed_keys': [c['key'] for c in summary['cases']]}))
    (root / 'verified-summary.json').write_text(json.dumps(result))
    emit(result)


def pool_release(clients, remote):
    probe = """import json,subprocess,sys,os
root = sys.argv[1]
count = 0
for line in subprocess.check_output(['ps','-eo','pid=,comm=,args='],text=True).splitlines():
 fields=line.split(None,2)
 if len(fields)!=3: continue
 pid,comm,args=fields
 if int(pid)==os.getpid() or root not in args: continue
 if comm.startswith('urma_hybrid') or (comm.startswith('python') and 'run_hybrid_dispatch.py' in args): count+=1
print(json.dumps({'owned':count}))
"""
    def check(client):
        stdin, stdout, stderr = client.exec_command(shlex.join(['python3', '-c', probe, remote]), timeout=30)
        stdin.close()
        raw, errors = stdout.read(1024), stderr.read(1024)
        assert stdout.channel.recv_exit_status() == 0 and not errors
        return json.loads(raw)['owned']
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(check, clients))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = read(parser.parse_args().args_file)
    assert (options['revision'], options['tree'], options['branch']) == (REVISION, TREE, BRANCH)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    root = Path.cwd() / 'urma-bench' / REVISION / f'pod-hybrid-short-skip{SKIP_CASES}'
    root.mkdir(parents=True, exist_ok=True)
    assert not (root / 'launch.json').exists(), 'ALREADY_LAUNCHED_INSPECT_RECEIPT'
    connected = {}
    stage = 'build'
    try:
        client = connect_hosts(connected, (4,))[0]
        dependencies = Path.cwd() / 'urma-bench/6e11dd554e18b42da60a7a94c57da415d38a03e1/pod-hidden5120-merge/source-git'
        code = build(connected_client=client, revision=REVISION, tree=TREE, branch=BRANCH,
                     remote='/tmp/mega-moe-ceab9981-hybrid-build-' + REVISION[:8],
                     root=root.with_name('pod-hybrid-build'), build_kind='hybrid', dependency_source=dependencies)
        if code != 0:
            return code
        built = read(root.with_name('pod-hybrid-build') / 'host0-build.stdout.json')
        assert built['status'] == 'PASS' and built['revision'] == REVISION and built['tree'] == TREE
        digest = built['builds'][0]['archive_sha256']
        stage = 'monitor_idle'
        clients = connect_hosts(connected)
        check_idle(clients, wait_seconds=300)
        stage = 'download_runtime'
        archive = root / 'sgl-runtime.tar.gz'
        with clients[4].open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.get('/tmp/mega-moe-ceab9981-hybrid-build-' + REVISION[:8] + '/sgl-runtime.tar.gz', str(archive))
        assert sha256(archive.read_bytes()).hexdigest() == digest
        remote = '/tmp/mega-moe-ceab9981-hybrid-short-' + REVISION[:8] + f'-skip{SKIP_CASES}'
        transport.REMOTE = remote
        stage = 'deploy'
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda client: transport.deploy(client, archive, digest), clients))
            (root / 'deploy.json').write_text(json.dumps({'nodes': 8, 'sha256': digest}))
            stage = 'idle_before_launch'
            check_idle(clients, wait_seconds=0)
            with (root / 'launch.json').open('x') as stream:
                json.dump({'revision': REVISION, 'tree': TREE, 'sha256': digest, 'cases': 375,
                           'utc': datetime.now(timezone.utc).isoformat(), 'launches_per_rank': 1, 'budget_seconds': BUDGET_SECONDS,
                           'skip_cases': SKIP_CASES}, stream)
            stage = 'benchmark'
            emit({'stage': stage, 'revision': REVISION, 'cases': 375, 'warmup': 10, 'samples': 10,
                  'ranks': 64, 'launches_per_rank': 1, 'budget_seconds': BUDGET_SECONDS})
            bootstrap = credentials()[0][0]
            codes = list(pool.map(lambda p: execute(*p, remote, bootstrap, root), enumerate(clients)))
        (root / 'node-exits.json').write_text(json.dumps(codes))
        stage = 'verify_release'
        released = list(pool_release(clients, remote))
        (root / 'release.json').write_text(json.dumps(released))
        emit({'owned_processes_after_run': released})
        assert released == [0] * 8, 'OWNED_TEST_PROCESS_STILL_RUNNING'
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
