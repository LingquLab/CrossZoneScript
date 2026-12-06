#!/usr/bin/env python3
"""容器中的固定版本准备与完整 BS 边界执行；输出只包含筛选后的验证证据。"""
import ast
from concurrent.futures import ThreadPoolExecutor
import contextlib
import csv
from hashlib import sha256
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import math
import os
from pathlib import Path
import signal
import shlex
import subprocess
import sys
import time

REPO_URL = 'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git'
REVISIONS = {'base': 'c69b0dae5f113b6dceb33c0649cac13241c26c5d',
             'candidate': '60b8da516b20af9a5952b130388139db811316fe'}
ROOT = Path('/workspace/codex-ceab9981-combine-ab')
RESULTS = Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-combine-ab')
DEPLOYMENT = Path('/opt/deepgemm-ep64')
CACHE = Path('/workspace/zzy/DeepGEMM-Ascend-public/.megamoe-runs/code')
PYTHON = '/usr/local/python3.12.13/bin/python3.12'
WRAPPER_SHA = '8826c96354c4583d09231357bae8f21dee6499521ac4e5418b557415ad64aba6'


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def run(argv, *, log, timeout=120, cwd=None, env=None):
    with log.open('wb') as stream:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdout=stream,
                             stderr=subprocess.STDOUT, start_new_session=True)
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # 先让固定版本启动器执行自身 finally 清理；仅向本次启动的控制进程发信号。
            p.terminate()
            try:
                p.wait(timeout=40)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=5)
            raise RuntimeError(f'COMMAND_FAILED:{log.name}:TIMEOUT') from None
    if p.returncode:
        raise RuntimeError(f'COMMAND_FAILED:{log.name}:{p.returncode}')
    return log.read_text(errors='replace')


def git(args, log, timeout=150):
    helper = Path('/workspace/zzy/DeepGEMM-Ascend-public/scripts/megamoe_git.sh')
    argv = ['bash', str(helper)] if helper.is_file() else ['git']
    return run(argv + args, log=log, timeout=timeout,
               env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})


def deployed_idle(log):
    """复用固定部署的本机与七个 peer 预检，不新增密码 SSH 或改写访问规则。"""
    loader = SourceFileLoader('combine_ab_deployment_status', str(DEPLOYMENT / 'bin/python3'))
    spec = spec_from_loader(loader.name, loader)
    deployment = module_from_spec(spec)
    loader.exec_module(deployment)
    tree = ast.parse((DEPLOYMENT / 'bin/python3').read_text())
    configured = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'configured')
    maps = [n for n in ast.walk(configured) if isinstance(n, ast.Call) and
            isinstance(n.func, ast.Attribute) and n.func.attr == 'map' and len(n.args) >= 2 and
            isinstance(n.args[0], ast.Name) and n.args[0].id == 'peer_preflight']
    assert len(maps) == 1
    # 使用启动器本身传给 peer_preflight 的同一份清单；不导出清单或配置。
    expression = ast.Expression(body=maps[0].args[1])
    peers = list(eval(compile(expression, '<installed-peer-list>', 'eval'), deployment.__dict__))
    assert len(peers) == 7
    with log.open('w') as stream, contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        if not deployment.idle():
            raise RuntimeError('DEPLOYED_MASTER_BUSY')
        with ThreadPoolExecutor(max_workers=7) as pool:
            list(pool.map(deployment.peer_preflight, peers))
    return {'status': 'PASS', 'nodes_checked': 8,
            'method': 'installed idle() and peer_preflight() over deployment SSH keys'}


def prepare(logs):
    repo = ROOT / 'repo'
    ROOT.mkdir(parents=True, exist_ok=True)
    if not (repo / '.git').is_dir():
        git(['init', str(repo)], logs / 'git-init.log')
    rows = []
    for label, revision in REVISIONS.items():
        git(['-C', str(repo), 'fetch', '--no-tags', REPO_URL, revision], logs / f'{label}-fetch.log')
        path = ROOT / label
        if not path.exists():
            git(['-C', str(repo), 'worktree', 'add', '--detach', str(path), revision],
                logs / f'{label}-checkout.log')
        actual = subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()
        assert actual == revision
        assert not subprocess.check_output(['git', '-C', str(path), 'status', '--porcelain'], text=True).strip()
        assert (path / 'tests/ep64-clock-align.default').read_text().strip() == '1'
        package = shlex.join(['bash', str(path / 'scripts/package_megamoe_run.sh'),
                             str(path), revision, PYTHON, str(CACHE)])
        command = 'source /opt/deepgemm-ep64/etc/worker-env.sh && ' + package
        started = time.monotonic()
        text = run(['bash', '-lc', command], log=logs / f'{label}-package.log', timeout=550)
        snapshot = Path(text.splitlines()[-1])
        assert snapshot.parent == CACHE and snapshot.name.startswith(revision + '-')
        libraries = list((snapshot / 'deep_gemm').glob('_C*.so'))
        assert len(libraries) == 1 and libraries[0].stat().st_size > 0
        rows.append({'variant': label, 'revision': revision,
                     'tree': subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD^{tree}'], text=True).strip(),
                     'snapshot': str(snapshot), 'native_sha256': sha256(libraries[0].read_bytes()).hexdigest(),
                     'package_seconds': round(time.monotonic() - started, 2), 'status': 'PASS'})
    handlers = []
    for path in sorted((DEPLOYMENT / 'bin').iterdir()):
        if not path.is_file() or path.stat().st_size > 200000:
            continue
        try:
            text = path.read_text()
        except (UnicodeError, OSError):
            continue
        handlers.append({'name': path.name,
                         'allows_skip_baseline_timing': '--skip-baseline-timing' in text,
                         'mentions_skip_baseline': '--skip-baseline' in text,
                         'mentions_correctness': 'correctness' in text,
                         'mentions_worker_restrictions': 'test_mega_moe.py' in text})
    report = {'status': 'PASS', 'action': 'prepare', 'builds': rows, 'npu_work_started': False,
              'stock_launcher_skips_correctness': True, 'deployment_handlers': handlers}
    save(RESULTS / 'prepared.json', report)
    return report


def verify_case(output, label, bs, timer, elapsed):
    revision = REVISIONS[label]
    config = json.loads((output / 'config.json').read_text())
    sync = json.loads((output / 'code_sync.json').read_text())
    assert sync['commit'] == revision
    assert config['num_tokens'] == [bs] and config['timer'] == timer
    assert config['clock_align'] == 1 and config['routing'] == 'balanced'
    assert config['combine_policy'] == 'auto' and config['low_latency'] == 1
    assert len(config['hosts']) == 8 and config['num_processes'] == 8
    assert not config['measure_timer']
    profiles = 0
    for rank in range(64):
        directory = output / f'node{rank // 8:02d}' / f'case001_bs{bs}_shared1'
        if timer == 0:
            with (directory / f'rank{rank:04d}_msprof.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            assert [int(row['iteration']) for row in rows] == list(range(1, 31))
            assert all(math.isfinite(float(row['duration_us'])) and float(row['duration_us']) > 0 for row in rows)
            profiles += 1
    row = {'variant': label, 'revision': revision, 'bs': bs, 'timer': timer,
           'status': 'PASS', 'verified_rank_profiles': profiles,
           'wall_seconds': round(elapsed, 2), 'output': str(output),
           'precision': 'SKIPPED_BY_PINNED_STOCK_LAUNCHER'}
    if timer == 0:
        with (output / 'rank_max_percentiles.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 1 and int(rows[0]['tokens_per_rank']) == bs
        assert int(rows[0]['ranks']) == 64 and int(rows[0]['iterations']) == 30
        for key in ('p50_us', 'p95_us', 'p99_us'):
            row[key] = float(rows[0][key])
            assert math.isfinite(row[key]) and row[key] > 0
    else:
        summary = json.loads((output / 'timer_summary.json').read_text())
        assert len(summary) == 64
        row['verified_timer_ranks'] = 64
    return row


def segment(options, logs):
    prepared = json.loads((RESULTS / 'prepared.json').read_text())
    assert {x['variant']: x['revision'] for x in prepared['builds']} == REVISIONS
    cases = options['cases']
    assert 1 <= len(cases) <= 12 and options['budget_seconds'] == 180
    completed, started = [], time.monotonic()
    for case in cases:
        assert set(case) == {'variant', 'bs', 'timer'}
        label, bs, timer = case['variant'], case['bs'], case['timer']
        assert label in REVISIONS and bs in (32, 64, 128, 256, 512, 1024) and timer in (0, 1)
        key = f'{label}-timer{timer}-bs{bs}'
        folder = RESULTS / (key + '-' + options['segment'])
        # 即使上一轮失败，也不重用其输出目录或自动重放。
        folder.mkdir(exist_ok=False)
        save(folder / 'launch.json', {'revision': REVISIONS[label], 'case': case, 'started': time.time()})
        source = ROOT / label
        assert subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() == REVISIONS[label]
        active = {'case': case, 'folder': str(folder), 'stage': 'deployment_preflight',
                  'launcher_attempted': False}
        save(logs / 'active-case.json', active)
        # 直接调用固定文件的 main，保留异常栈；原 __main__ 会把异常折叠为一行。
        entry = source / 'scripts/run_deployed_megamoe_ep64.py'
        bootstrap = ('import importlib.util,sys; '
                     's=importlib.util.spec_from_file_location("combine_ab_entry",sys.argv[1]); '
                     'm=importlib.util.module_from_spec(s); s.loader.exec_module(m); '
                     'sys.exit(m.main(sys.argv[2:]))')
        argv = ['/usr/bin/python3', '-B', '-c', bootstrap, str(entry),
                '--timer', str(timer), '--bs', str(bs), '--combine-policy', 'auto',
                '--routing', 'balanced', '--timeout', '300']
        row_preflight = deployed_idle(folder / 'preflight.log')
        start = time.monotonic()
        active.update(stage='launcher', launcher_attempted=True)
        save(logs / 'active-case.json', active)
        run(argv, log=folder / 'controller.log', timeout=550, cwd=folder)
        outputs = list(folder.glob('megamoe_ep64_timer*'))
        assert len(outputs) == 1 and outputs[0].is_dir()
        output = outputs[0]
        row = verify_case(output, label, bs, timer, time.monotonic() - start)
        row['preflight'] = row_preflight
        save(folder / 'verified.json', row)
        row['post_run_preflight'] = deployed_idle(folder / 'release-preflight.log')
        save(folder / 'verified.json', row)
        completed.append(row)
        save(logs / 'checkpoint.json', {'completed': completed})
        if time.monotonic() - started >= options['budget_seconds']:
            break
    return {'status': 'PASS', 'action': 'run', 'completed': completed,
            'remaining_cases': cases[len(completed):], 'wall_seconds': round(time.monotonic() - started, 2),
            'stopped_at_complete_bs_boundary': True,
            'results_root': str(RESULTS)}


def main():
    options = json.loads(sys.argv[1])
    assert options['container'] == 'deepep_test'
    assert options['action'] in ('prepare', 'run')
    assert sha256((DEPLOYMENT / 'bin/python3').read_bytes()).hexdigest() == WRAPPER_SHA
    RESULTS.mkdir(parents=True, exist_ok=True)
    logs = RESULTS / ('segment-' + options['action'] + '-' + options['segment'])
    logs.mkdir(exist_ok=False)
    try:
        report = prepare(logs) if options['action'] == 'prepare' else segment(options, logs)
        save(logs / 'result.json', report)
        print(json.dumps(report, allow_nan=False))
        return 0
    except Exception as exc:
        # 原始命令输出保存在结果目录，只导出受控错误类型和阶段日志文件名。
        reason = str(exc) if isinstance(exc, RuntimeError) and str(exc).startswith('COMMAND_FAILED:') else None
        report = {'status': 'FAIL', 'action': options['action'], 'error_type': type(exc).__name__,
                  'reason': reason, 'retained_logs': str(logs),
                  'inspect_before_retry': True}
        active_path = logs / 'active-case.json'
        if active_path.is_file():
            report['active_case'] = json.loads(active_path.read_text())
        elif options['action'] == 'prepare':
            report['npu_work_started'] = False
        save(logs / 'result.json', report)
        print(json.dumps(report))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
