#!/usr/bin/env python3
"""容器中的固定版本准备与完整 BS 边界执行；输出只包含筛选后的验证证据。"""
import csv
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import signal
import shlex
import subprocess
import sys
import time
import traceback

REPO_URL = 'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git'
REVISIONS = {'base': 'a498698415570fe47b11a34ab788ccb8e0be5218',
             'candidate': '75111721bf173d3e7edbe206bb998320267cc512'}
ROOT = Path('/workspace/codex-e1cbe846-prereduce-ab')
RESULTS = Path('/deepep-test/megamoe-ep64-results/codex-e1cbe846-prereduce-ab')
DEPLOYMENT = Path('/opt/deepgemm-ep64')
CACHE = Path('/workspace/zzy/DeepGEMM-Ascend-public/.megamoe-runs/code')
PYTHON = '/usr/local/python3.12.13/bin/python3.12'
BATCH_SIZES = [32, 64, 128, 256, 512, 1024]
WRAPPER_SHA = '8826c96354c4583d09231357bae8f21dee6499521ac4e5418b557415ad64aba6'

ENTRY_BOOTSTRAP = r'''
import importlib.util,pathlib,sys,time,traceback
spec=importlib.util.spec_from_file_location('combine_ab_entry',sys.argv[1])
entry=importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
deadline=time.monotonic()+300
last_report=None
while True:
 try:
  sys.exit(entry.main(sys.argv[2:]))
 except (BlockingIOError,RuntimeError) as error:
  frames=list(traceback.walk_tb(error.__traceback__))
  frame,line=frames[-1]
  installed=frame.f_code.co_filename=='/opt/deepgemm-ep64/bin/python3'
  contention=installed and (
   isinstance(error,BlockingIOError) and line==40 or
   isinstance(error,RuntimeError) and line==42 and str(error)=='There are running NPU processes on the master')
  # 只重试已核实的锁/本机占用预检，创建过输出目录就绝不重放。
  if not contention or list(pathlib.Path.cwd().glob('megamoe_ep64_timer*')):
   raise
  now=time.monotonic()
  if now>=deadline:
   print('RESOURCE_BUSY_TIMEOUT: yielded without starting workers',flush=True)
   sys.exit(75)
  if last_report is None or now-last_report>=30:
   print('RESOURCE_BUSY_WAIT: yielding to the current workload',flush=True)
   last_report=now
  time.sleep(min(5,deadline-now))
'''


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def run(argv, *, log, timeout=120, cwd=None, env=None, resource_busy=False):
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
    if resource_busy and p.returncode == 75:
        return None
    if p.returncode:
        raise RuntimeError(f'COMMAND_FAILED:{log.name}:{p.returncode}')
    return log.read_text(errors='replace')


def git(args, log, timeout=150):
    helper = Path('/workspace/zzy/DeepGEMM-Ascend-public/scripts/megamoe_git.sh')
    argv = ['bash', str(helper)] if helper.is_file() else ['git']
    return run(argv + args, log=log, timeout=timeout,
               env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})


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


def verify_case(output, label, bs, timer, elapsed, batch_sizes=None):
    batch_sizes = [bs] if batch_sizes is None else batch_sizes
    revision = REVISIONS[label]
    config = json.loads((output / 'config.json').read_text())
    sync = json.loads((output / 'code_sync.json').read_text())
    assert sync['commit'] == revision
    assert config['num_tokens'] == batch_sizes and config['timer'] == timer
    case_idx = batch_sizes.index(bs) + 1
    assert config['clock_align'] == 1 and config['routing'] == 'balanced'
    assert config['combine_policy'] == 'auto' and config['low_latency'] == 1
    assert len(config['hosts']) == 8 and config['num_processes'] == 8
    assert not config['measure_timer']
    profiles = 0
    rank_durations = []
    rank_spans, rank_cleanup = [], []
    for rank in range(64):
        directory = output / f'node{rank // 8:02d}' / f'case{case_idx:03d}_bs{bs}_shared1'
        if timer == 0:
            with (directory / f'rank{rank:04d}_msprof.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            assert [int(row['iteration']) for row in rows] == list(range(1, 31))
            assert all(math.isfinite(float(row['duration_us'])) and float(row['duration_us']) > 0 for row in rows)
            rank_durations.append([float(row['duration_us']) for row in rows])
            spans = [float(row['span_duration_us']) for row in rows]
            cleanup = [float(row['cleanup_duration_us']) for row in rows]
            assert all(math.isfinite(span) and math.isfinite(tail) and tail > 0 and
                       span + 1e-6 >= main + tail
                       for span, tail, main in zip(spans, cleanup, rank_durations[-1]))
            rank_spans.append(spans)
            rank_cleanup.append(cleanup)
            profiles += 1
    row = {'variant': label, 'revision': revision, 'bs': bs, 'timer': timer,
           'status': 'PASS', 'verified_rank_profiles': profiles,
           'launch_wall_seconds': round(elapsed, 2), 'output': str(output),
           'precision': 'SKIPPED_BY_PINNED_STOCK_LAUNCHER'}
    if timer == 0:
        maxima = [max(values) for values in zip(*rank_durations)]
        row['rank_max_mean_us'] = sum(maxima) / len(maxima)
        span_maxima = sorted(max(values) for values in zip(*rank_spans))
        row['rank_max_span_mean_us'] = sum(span_maxima) / len(span_maxima)
        if rank_cleanup:
            row['rank_max_cleanup_mean_us'] = sum(max(values) for values in zip(*rank_cleanup)) / 30
        for name, quantile in (('span_p50_us', .5), ('span_p95_us', .95), ('span_p99_us', .99)):
            position = quantile * (len(span_maxima) - 1)
            low, high = math.floor(position), math.ceil(position)
            row[name] = span_maxima[low] + (position - low) * (span_maxima[high] - span_maxima[low])
        row['slowest_rank_mean_us'] = max(sum(values) / len(values) for values in rank_durations)
        with (output / 'rank_max_percentiles.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        assert [int(row['tokens_per_rank']) for row in rows] == batch_sizes
        rows = [rows[case_idx - 1]]
        assert int(rows[0]['ranks']) == 64 and int(rows[0]['iterations']) == 30
        for key in ('p50_us', 'p95_us', 'p99_us'):
            row[key] = float(rows[0][key])
            assert math.isfinite(row[key]) and row[key] > 0
    else:
        summary = json.loads((output / 'timer_summary.json').read_text())
        assert len(summary) == 64 * len(batch_sizes)
        assert sorted(row['rank'] for row in summary if row['tokens_per_rank'] == bs) == list(range(64))
        row['verified_timer_ranks'] = 64
    return row


def segment(options, logs):
    if not (RESULTS / 'prepared.json').is_file():
        return {'status': 'NOT_READY', 'action': 'run', 'reason': 'preparation_missing',
                'npu_work_started': False, 'completed': [], 'remaining_cases': options['cases']}
    prepared = json.loads((RESULTS / 'prepared.json').read_text())
    assert {x['variant']: x['revision'] for x in prepared['builds']} == REVISIONS
    cases = options['cases']
    assert 1 <= len(cases) <= 12 and options['budget_seconds'] in (180, 600)
    completed, started = [], time.monotonic()
    stop_reason = 'all_requested_cases_completed'
    for case in cases:
        assert set(case) == {'variant', 'bs', 'timer'}
        label, bs, timer = case['variant'], case['bs'], case['timer']
        batch_sizes = bs if isinstance(bs, list) else [bs]
        assert label in REVISIONS and timer in (0, 1)
        assert batch_sizes == BATCH_SIZES or (len(batch_sizes) == 1 and batch_sizes[0] in BATCH_SIZES)
        # Omitting --bs uses the pinned launcher's complete six-BS default.
        bs_args = [] if batch_sizes == BATCH_SIZES else ['--bs', str(batch_sizes[0])]
        key = f'{label}-timer{timer}-bs' + ('all' if len(batch_sizes) > 1 else str(bs))
        folder = RESULTS / (key + '-' + options['segment'])
        # 即使上一轮失败，也不重用其输出目录或自动重放。
        folder.mkdir(exist_ok=False)
        save(folder / 'launch.json', {'revision': REVISIONS[label], 'case': case, 'started': time.time()})
        source = ROOT / label
        assert subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() == REVISIONS[label]
        active = {'case': case, 'folder': str(folder), 'stage': 'launcher_setup',
                  'launcher_attempted': False}
        save(logs / 'active-case.json', active)
        # 直接调用固定文件的 main，保留异常栈；原 __main__ 会把异常折叠为一行。
        entry = source / 'scripts/run_deployed_megamoe_ep64.py'
        argv = ['/usr/bin/python3', '-B', '-c', ENTRY_BOOTSTRAP, str(entry),
                '--timer', str(timer), *bs_args, '--combine-policy', 'auto',
                '--routing', 'balanced', '--timeout', '300']
        start = time.monotonic()
        active.update(stage='launcher', launcher_attempted=True)
        save(logs / 'active-case.json', active)
        text = run(argv, log=folder / 'controller.log', timeout=850, cwd=folder, resource_busy=True)
        if text is None:
            active.update(stage='yielded_for_busy', worker_launched=False)
            save(logs / 'active-case.json', active)
            stop_reason = 'resource_busy_after_300_seconds'
            break
        outputs = list(folder.glob('megamoe_ep64_timer*'))
        assert len(outputs) == 1 and outputs[0].is_dir()
        output = outputs[0]
        elapsed = time.monotonic() - start
        rows = [verify_case(output, label, size, timer, elapsed, batch_sizes) for size in batch_sizes]
        row = rows[0] if len(rows) == 1 else {
            'variant': label, 'revision': REVISIONS[label], 'batch_sizes': batch_sizes,
            'timer': timer, 'status': 'PASS', 'wall_seconds': round(elapsed, 2), 'results': rows}
        row['worker_exit_evidence'] = 'fixed launcher waited for all eight node jobs to exit zero before verification'
        save(folder / 'verified.json', row)
        completed.append(row)
        save(logs / 'checkpoint.json', {'completed': completed})
        if time.monotonic() - started >= options['budget_seconds']:
            stop_reason = 'segment_budget_reached_after_complete_launch'
            break
    return {'status': 'PASS' if len(completed) == len(cases) else 'PARTIAL',
            'action': 'run', 'completed': completed, 'stop_reason': stop_reason,
            'remaining_cases': cases[len(completed):], 'wall_seconds': round(time.monotonic() - started, 2),
            'stopped_at_complete_launch_boundary': True,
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
        report['exception_tail'] = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__)).splitlines()[-8:]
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
