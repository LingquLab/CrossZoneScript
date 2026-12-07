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
import shutil
import importlib.util
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

REPO_URL = 'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git'
REVISIONS = {'base': 'c69b0dae5f113b6dceb33c0649cac13241c26c5d',
             'candidate': '60b8da516b20af9a5952b130388139db811316fe'}
ROOT = Path('/workspace/codex-ceab9981-combine-ab')
RESULTS = Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-combine-ab')
DEPLOYMENT = Path('/opt/deepgemm-ep64')
CACHE = Path('/workspace/zzy/DeepGEMM-Ascend-public/.megamoe-runs/code')
PYTHON = '/usr/local/python3.12.13/bin/python3.12'
WRAPPER_SHA = '8826c96354c4583d09231357bae8f21dee6499521ac4e5418b557415ad64aba6'
SYNC_ABLATION = False

ENTRY_BOOTSTRAP = r'''
import importlib.util,os,pathlib,sys,time,traceback
spec=importlib.util.spec_from_file_location('combine_ab_entry',sys.argv[1])
entry=importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
wait_seconds=int(os.environ.get('CODEX_EP64_RESOURCE_WAIT_SECONDS','300'))
assert wait_seconds in (300,1800)
deadline=time.monotonic()+wait_seconds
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
    main_samples, span_samples, cleanup_samples = [], [], []
    for rank in range(64):
        directory = output / f'node{rank // 8:02d}' / f'case001_bs{bs}_shared1'
        if timer == 0:
            with (directory / f'rank{rank:04d}_msprof.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            assert [int(row['iteration']) for row in rows] == list(range(1, 31))
            assert all(math.isfinite(float(row['duration_us'])) and float(row['duration_us']) > 0 for row in rows)
            if SYNC_ABLATION:
                main = [float(row['duration_us']) for row in rows]
                span = [float(row['span_duration_us']) for row in rows]
                cleanup = [float(row['cleanup_duration_us']) for row in rows]
                assert all(math.isfinite(s) and math.isfinite(c) and c > 0 and s + 1e-6 >= m + c
                           for m, s, c in zip(main, span, cleanup))
                main_samples.append(main)
                span_samples.append(span)
                cleanup_samples.append(cleanup)
            profiles += 1
    row = {'variant': label, 'revision': revision, 'bs': bs, 'timer': timer,
           'status': 'PASS', 'verified_rank_profiles': profiles,
           'wall_seconds': round(elapsed, 2), 'output': str(output),
           'precision': 'SKIPPED_BY_PINNED_STOCK_LAUNCHER'}
    if timer == 0:
        if SYNC_ABLATION:
            def stats(samples):
                maxima = sorted(max(values) for values in zip(*samples))
                def percentile(q):
                    position = q * (len(maxima) - 1)
                    low, high = math.floor(position), math.ceil(position)
                    return maxima[low] + (position - low) * (maxima[high] - maxima[low])
                return sum(maxima) / len(maxima), {name: percentile(q) for name, q in (
                    ('p50_us', .5), ('p95_us', .95), ('p99_us', .99))}
            row['rank_max_mean_us'], main_percentiles = stats(main_samples)
            row['rank_max_span_mean_us'], span_percentiles = stats(span_samples)
            row['rank_max_cleanup_mean_us'], _ = stats(cleanup_samples)
            row.update({'span_' + key: value for key, value in span_percentiles.items()})
        with (output / 'rank_max_percentiles.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 1 and int(rows[0]['tokens_per_rank']) == bs
        assert int(rows[0]['ranks']) == 64 and int(rows[0]['iterations']) == 30
        for key in ('p50_us', 'p95_us', 'p99_us'):
            row[key] = float(rows[0][key])
            assert math.isfinite(row[key]) and row[key] > 0
            if SYNC_ABLATION:
                assert math.isclose(row[key], main_percentiles[key], rel_tol=1e-8, abs_tol=1e-6)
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
    wait_seconds = options.get('resource_wait_seconds', 300)
    assert wait_seconds in (300, 1800)
    resumed = []
    for previous in options.get('resume_segments', []):
        assert previous in ('sentinel-candidate-1', 'sentinel-candidate-2')
        previous_root = RESULTS / ('segment-run-' + previous)
        result = json.loads((previous_root / 'result.json').read_text())
        assert result['status'] in ('PASS', 'PARTIAL'), 'PREDECESSOR_NEEDS_DIAGNOSIS'
        # Bridge 退出不保证远端退出，必须检查本段独占 cwd 及编排参数。
        for process in Path('/proc').iterdir():
            if not process.name.isdecimal() or int(process.name) == os.getpid():
                continue
            try:
                if not (process / 'comm').read_text().strip().startswith('python'):
                    continue
                cwd = Path(os.readlink(process / 'cwd'))
                assert not (cwd.parent == RESULTS and cwd.name.endswith('-' + previous)), 'PREDECESSOR_CONTROLLER_ACTIVE'
                for argument in (process / 'cmdline').read_bytes().decode(errors='replace').split('\0'):
                    if not argument.startswith('{'):
                        continue
                    try:
                        value = json.loads(argument)
                    except ValueError:
                        continue
                    assert not (isinstance(value, dict) and value.get('action') == 'run' and
                                value.get('segment') == previous), 'PREDECESSOR_ORCHESTRATOR_ACTIVE'
            except (OSError, ProcessLookupError):
                pass
        for row in result.get('completed', []):
            assert row['revision'] == REVISIONS[row['variant']] and row['status'] == 'PASS'
            resumed.append(row)
    done = {(row['variant'], row['bs'], row['timer']) for row in resumed}
    cases = [case for case in cases if (case['variant'], case['bs'], case['timer']) not in done]
    completed, started = [], time.monotonic()
    stop_reason = 'all_requested_cases_completed'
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
        active = {'case': case, 'folder': str(folder), 'stage': 'launcher_setup',
                  'launcher_attempted': False}
        save(logs / 'active-case.json', active)
        # 直接调用固定文件的 main，保留异常栈；原 __main__ 会把异常折叠为一行。
        entry = source / 'scripts/run_deployed_megamoe_ep64.py'
        argv = ['/usr/bin/python3', '-B', '-c', ENTRY_BOOTSTRAP, str(entry),
                '--timer', str(timer), '--bs', str(bs), '--combine-policy', 'auto',
                '--routing', 'balanced', '--timeout', '300']
        start = time.monotonic()
        active.update(stage='launcher', launcher_attempted=True)
        save(logs / 'active-case.json', active)
        text = run(argv, log=folder / 'controller.log', timeout=wait_seconds + 550, cwd=folder,
                   env={**os.environ, 'CODEX_EP64_RESOURCE_WAIT_SECONDS': str(wait_seconds)}, resource_busy=True)
        if text is None:
            active.update(stage='yielded_for_busy', worker_launched=False)
            save(logs / 'active-case.json', active)
            stop_reason = f'resource_busy_after_{wait_seconds}_seconds'
            break
        outputs = list(folder.glob('megamoe_ep64_timer*'))
        assert len(outputs) == 1 and outputs[0].is_dir()
        output = outputs[0]
        row = verify_case(output, label, bs, timer, time.monotonic() - start)
        row['worker_exit_evidence'] = 'fixed launcher waited for all eight node jobs to exit zero before verification'
        save(folder / 'verified.json', row)
        completed.append(row)
        save(logs / 'checkpoint.json', {'completed': completed})
        if time.monotonic() - started >= options['budget_seconds']:
            stop_reason = 'segment_budget_reached_after_complete_bs'
            break
    return {'status': 'PASS' if len(completed) == len(cases) else 'PARTIAL',
            'action': 'run', 'completed': completed, 'stop_reason': stop_reason,
            'revisions': REVISIONS,
            'resumed_completed': resumed, 'resource_wait_seconds': wait_seconds,
            'remaining_cases': cases[len(completed):], 'wall_seconds': round(time.monotonic() - started, 2),
            'stopped_at_complete_bs_boundary': True,
            'results_root': str(RESULTS)}


def collect_saved(options, logs):
    """只收集已经完成的固定 BS32 文件，不调用任何启动或设备 API。"""
    assert options['study'] == 'sentinel-deadline'
    assert options['segment'] in ('deadline-recover-1', 'deadline-recover-2')
    case = RESULTS / 'candidate-timer0-bs32-deadline-candidate-1'
    outputs = list(case.glob('megamoe_ep64_timer*'))
    assert len(outputs) == 1
    original = outputs[0]
    for process in Path('/proc').iterdir():
        if not process.name.isdecimal() or int(process.name) == os.getpid():
            continue
        try:
            assert not ((process / 'comm').read_text().strip().startswith('python') and
                        os.readlink(process / 'cwd') == str(case)), 'CONTROLLER_STILL_ACTIVE'
        except (OSError, ProcessLookupError):
            pass
    config = json.loads((original / 'config.json').read_text())
    assert config['num_tokens'] == [32] and config['timer'] == 0
    assert json.loads((original / 'code_sync.json').read_text())['commit'] == REVISIONS['candidate']
    assert len(config['hosts']) == 8
    output = logs / original.name
    output.mkdir()
    for name in ('config.json', 'code_sync.json'):
        shutil.copy2(original / name, output / name)
    shutil.copytree(original / 'node00', output / 'node00')
    for node in range(8):
        text = (original / f'node{node:02d}.log').read_text()
        assert 'timer=off |' in text and 'Traceback (most recent call last)' not in text
        shutil.copy2(original / f'node{node:02d}.log', output / f'node{node:02d}.log')
    # 与部署器相同的受限传输入口负责将逻辑工作路径映射到节点结果目录。
    env = {**os.environ, 'PATH': str(DEPLOYMENT / 'libexec') + ':' + os.environ['PATH']}
    def collect(node):
        stage = Path(config['run_dir']) / original.name / f'node{node:02d}'
        argv = ['scp', '-r', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                '-o', 'StrictHostKeyChecking=accept-new',
                f'{config["hosts"][node]}:{stage}', str(output / f'node{node:02d}')]
        run(argv, log=logs / f'collect-node{node:02d}.log', timeout=90, env=env)
    with ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(collect, range(1, 8)))
    spec = importlib.util.spec_from_file_location('saved_ep64_verifier', ROOT / 'candidate/scripts/run_megamoe_ep64.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # verify 会移动 timeline；只在新收集目录操作，原始节点文件保留。
    with (logs / 'verification.log').open('w') as stream:
        from contextlib import redirect_stdout
        with redirect_stdout(stream):
            module.verify(SimpleNamespace(**config), output)
    row = verify_case(output, 'candidate', 32, 0, 0)
    row['worker_exit_evidence'] = 'saved eight node completion logs; no benchmark was relaunched'
    row['recovered_from'] = str(original)
    save(case / 'verified.json', row)
    return {'status': 'PASS', 'action': 'collect_saved', 'completed': [row],
            'tests_started': False, 'revisions': REVISIONS, 'results_root': str(RESULTS)}


def main():
    global ROOT, RESULTS, REVISIONS, SYNC_ABLATION
    options = json.loads(sys.argv[1])
    assert options['container'] == 'deepep_test'
    assert options['action'] in ('prepare', 'run', 'prepare_run', 'collect_saved')
    study = options.get('study', 'data-as-flag')
    assert study in ('data-as-flag', 'sentinel', 'sentinel-collective', 'sentinel-deadline', 'sync-upper-bound')
    if study == 'sentinel':
        ROOT = Path('/workspace/codex-ceab9981-combine-sentinel')
        RESULTS = Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-combine-sentinel')
        REVISIONS = {'base': 'c69b0dae5f113b6dceb33c0649cac13241c26c5d',
                     'candidate': 'e1325cea7f450ae6381e616f04ec9d3479153e54'}
    elif study == 'sentinel-collective':
        ROOT = Path('/workspace/codex-ceab9981-sentinel-collective')
        RESULTS = Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-sentinel-collective')
        REVISIONS = {'base': 'c69b0dae5f113b6dceb33c0649cac13241c26c5d',
                     'candidate': '8e2663a5b662d911ac58a14402de85412a00ea26'}
    elif study == 'sentinel-deadline':
        ROOT = Path('/workspace/codex-ceab9981-sentinel-deadline')
        RESULTS = Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-sentinel-deadline')
        REVISIONS = {'base': 'c69b0dae5f113b6dceb33c0649cac13241c26c5d',
                     'candidate': '89221feba629c5154a6616b25321db62814a0225'}
    elif study == 'sync-upper-bound':
        ROOT = Path('/workspace/codex-ceab9981-sync-upper-bound')
        RESULTS = Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-sync-upper-bound')
        REVISIONS = {'base': 'a498698415570fe47b11a34ab788ccb8e0be5218',
                     'candidate': '75111721bf173d3e7edbe206bb998320267cc512'}
        SYNC_ABLATION = True
    assert sha256((DEPLOYMENT / 'bin/python3').read_bytes()).hexdigest() == WRAPPER_SHA
    RESULTS.mkdir(parents=True, exist_ok=True)
    logs = RESULTS / ('segment-' + options['action'] + '-' + options['segment'])
    logs.mkdir(exist_ok=False)
    try:
        if options['action'] == 'collect_saved':
            report = collect_saved(options, logs)
        elif options['action'] == 'prepare_run':
            preparation = prepare(logs)
            report = segment(options, logs)
            report['preparation'] = preparation
        else:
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
