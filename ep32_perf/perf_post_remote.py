"""Remote post-run evidence collector for EP32 BS32 correctness+perf runs."""
import pathlib, json, re, os, time

r = pathlib.Path(RUN_ROOT)
summary = json.loads((r / 'sampler-summary.json').read_text(encoding='utf-8')) if (r / 'sampler-summary.json').is_file() else {}
guards = []
first_errors = []
addresses = []
fallback = []

files = []
for sub in (r, r / 'logs', r / 'guard-active-once', r / 'guard-evidence'):
    if not sub.is_dir():
        continue
    if sub == r:
        for p in sub.iterdir():
            if p.is_file() and p.suffix in ('.log', '.jsonl') and p.stat().st_size < 32 * 1024 * 1024:
                files.append(p)
    else:
        for p in sub.rglob('*'):
            if p.is_file() and p.suffix in ('.log', '.jsonl') and p.stat().st_size < 32 * 1024 * 1024:
                files.append(p)

for w in summary.get('workers', []):
    for d in ('/root/ascend/log/debug/plog', '/root/ascend/log/run/plog'):
        dp = pathlib.Path(d)
        if not dp.is_dir():
            continue
        for p in dp.glob('plog-' + str(w['pid']) + '_*'):
            if p.is_file() and p.stat().st_mtime >= w['first_seen_wall'] - 15 and p.stat().st_size < 32 * 1024 * 1024:
                files.append(p)

for p in dict.fromkeys(files):
    for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
        if not first_errors and re.search(r'RuntimeError:|AssertionError:|errorStr:|what\(\):|507035', line):
            first_errors.append({'file': str(p), 'text': line[:750]})
        if 'RaSocketInit' in line and len(addresses) < 2:
            addresses.append(line[:450])
        if 'fallback success' in line.lower() and 'rootinfo' in line.lower() and len(fallback) < 2:
            fallback.append(line[:450])

GUARD_FIELDS = (
    'status', 'exit_code', 'cleanup_confirmed', 'samples_acceptable',
    'exclusive_samples_acceptable', 'runtime_contended', 'contention_sample_count',
    'sample_quality', 'reason', 'launcher_started',
)
for sub in (r / 'guard-active-once', r / 'guard-evidence'):
    if sub.is_dir():
        for p in sub.rglob('guard-result.json'):
            try:
                v = json.loads(p.read_text(encoding='utf-8'))
                guards.append({k: v.get(k) for k in GUARD_FIELDS})
            except ValueError:
                pass

PERF_KEYS = (
    'measurement', 'kernel', 'perf_tail', 'summary_statistics_scope', 'kernel_samples',
    'mean_kernel_us', 'p50_kernel_us', 'p90_kernel_us', 'p99_kernel_us',
    'min_rank_mean_kernel_us', 'median_rank_mean_kernel_us', 'max_rank_mean_kernel_us',
    'fastest_rank', 'slowest_rank',
)

report = None
p = r / 'perf-result.json'
if p.is_file():
    v = json.loads(p.read_text(encoding='utf-8'))
    cfg = v.get('config', {})
    results = []
    for row in v.get('results', []):
        comparison = row.get('comparison') or {}
        dispatch_raw = row.get('dispatch')
        dispatch_brief = None
        if isinstance(dispatch_raw, dict):
            dispatch_brief = {k: dispatch_raw.get(k) for k in PERF_KEYS if k in dispatch_raw}
        results.append({
            'case_id': row.get('case_id'),
            'route': row.get('route'),
            'correctness': row.get('correctness'),
            'backend': row.get('backend'),
            'tested_operations': row.get('tested_operations'),
            'config': row.get('config'),
            'route_sha256': comparison.get('route_sha256'),
            'seed': comparison.get('seed'),
            'perf_enabled': comparison.get('perf_enabled'),
            'warmup': comparison.get('warmup'),
            'num_iters': comparison.get('num_iters'),
            'perf_tail': comparison.get('perf_tail'),
            'trace_ops': comparison.get('trace_ops'),
            'dispatch': dispatch_brief,
        })
    report = {k: v.get(k) for k in ('status', 'world_size', 'case_count', 'result_count')}
    report.update(
        skip_check=cfg.get('skip_check'),
        skip_perf_test=cfg.get('skip_perf_test'),
        trace_ops=cfg.get('trace_ops'),
        seed=cfg.get('seed'),
        warmup=cfg.get('warmup'),
        num_iters=cfg.get('num_iters'),
        perf_tail=cfg.get('perf_tail'),
        results=results,
        all_results_explicitly_passed=bool(results) and all(x['correctness'] == 'passed' for x in results),
    )

cache = ('EP_JIT_CACHE_DIR=' + str(r / 'jit-cache')).encode()

def candidates():
    out = []
    for proc in pathlib.Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            if cache in (proc / 'environ').read_bytes().split(b'\0') and (proc / 'stat').read_text().rsplit(')', 1)[1].split()[0] != 'Z':
                out.append(int(proc.name))
        except OSError:
            pass
    return out

before = candidates()
deadline = time.monotonic() + 8
while before and time.monotonic() < deadline:
    time.sleep(0.2)
    before = candidates()
after = candidates()

out = {
    'report': report,
    'guard_results': guards,
    'first_errors': first_errors,
    'provider_socket_addresses': addresses,
    'rootinfo_native_fallback': fallback,
    'worker_count': summary.get('worker_count', 0),
    'worker_soft_limits': sorted({w['soft_nofile'] for w in summary.get('workers', [])}),
    'compiler_commands': summary.get('compiler_commands', []),
    'mapped_providers': summary.get('mapped_providers', []),
    'cleanup_confirmed_now': not after,
    'live_before': before,
    'live_after': after,
    'unknown_live_not_signaled': list(after),
    'ownership_signatures': {'signals': 'unchanged OwnedSession pidfd cleanup only; reporter sends no signals'},
}
(r / 'post-result-evidence.json').write_text(json.dumps(out, indent=2), encoding='utf-8')
print(json.dumps(out))
