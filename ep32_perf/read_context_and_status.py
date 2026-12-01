"""Read-only context reader: dcd2752 reference perf summary + current live status/occupancy."""
import pathlib, json, runpy, concurrent.futures, time, sys

PERF_KEYS = (
    'measurement', 'kernel', 'perf_tail', 'summary_statistics_scope', 'kernel_samples',
    'mean_kernel_us', 'p50_kernel_us', 'p90_kernel_us', 'p99_kernel_us',
    'min_rank_mean_kernel_us', 'median_rank_mean_kernel_us', 'max_rank_mean_kernel_us',
    'fastest_rank', 'slowest_rank',
)

def load_args():
    files = pathlib.Path(__file__).resolve().parent
    arg_file = files.parent.parent / 'args.json'
    if arg_file.is_file():
        return json.loads(arg_file.read_text(encoding='utf-8'))
    if len(sys.argv) > 1:
        return json.loads(sys.argv[1])
    return {}

def main():
    args = load_args()
    state = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    series = state / 'cann93-deepep-f958288f'
    m = runpy.run_path(str(state / 'productfa10-performance-driver.py'))
    agents = {v['host']: v['result'] for v in json.loads((series / 'monitor-deployment.json').read_text(encoding='utf-8'))}

    out = {'read_only': True, 'utc_epoch': time.time(), 'dcd2752_reference': None, 'perf_status': None, 'hosts': []}

    status_file = series / 'ad75-ep32-perf-status.json'
    if status_file.is_file():
        try:
            out['perf_status'] = json.loads(status_file.read_text(encoding='utf-8'))
        except Exception as e:
            out['perf_status'] = {'parse_error': type(e).__name__}

    dcd_code = r"""import pathlib, json
p = pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/cann930-dcd2752/results/ubx_bs32_ep32_dcd2752_cann930_reset_19/summary.json')
if not p.is_file():
    print(json.dumps({'exists': False}))
else:
    v = json.loads(p.read_text(encoding='utf-8'))
    keys = ('measurement','kernel','perf_tail','summary_statistics_scope','kernel_samples','mean_kernel_us','p50_kernel_us','p90_kernel_us','p99_kernel_us','min_rank_mean_kernel_us','median_rank_mean_kernel_us','max_rank_mean_kernel_us','fastest_rank','slowest_rank')
    rows = []
    for row in v.get('results', []):
        comp = row.get('comparison') or {}
        d = row.get('dispatch')
        rows.append({
            'route': row.get('route'),
            'correctness': row.get('correctness'),
            'config': row.get('config'),
            'route_sha256': comp.get('route_sha256'),
            'seed': comp.get('seed'),
            'warmup': comp.get('warmup'),
            'num_iters': comp.get('num_iters'),
            'perf_tail': comp.get('perf_tail'),
            'dispatch': {k: d.get(k) for k in keys if k in d} if isinstance(d, dict) else None,
        })
    print(json.dumps({'exists': True, 'status': v.get('status'), 'world_size': v.get('world_size'), 'results': rows}))
"""
    try:
        out['dcd2752_reference'] = m['remote']('90.90.93.83', dcd_code, 30)
    except Exception as e:
        out['dcd2752_reference'] = {'error': type(e).__name__ + ': ' + str(e)[-250:]}

    probe_code = r"""import pathlib, json, os, importlib.util, sys
live_tagged = []
for p in pathlib.Path('/proc').iterdir():
    if not p.name.isdigit() or int(p.name) == os.getpid():
        continue
    try:
        env = (p / 'environ').read_bytes().split(b'\0')
        matches = [x.decode('utf-8', 'replace') for x in env if x.startswith(b'DEEPEP_CANN93_EXPERIMENT=')]
        if matches:
            fields = (p / 'stat').read_text().rsplit(')', 1)[1].split()
            if fields[0] != 'Z':
                live_tagged.append({'pid': int(p.name), 'state': fields[0], 'tag': matches[0].split('=', 1)[1][:32]})
    except OSError:
        continue
gpath = pathlib.Path('/root/deepep-test-validation/native-opt93-2609-correctness-b98a0237c036/private-guard/guard.py')
if not gpath.is_file():
    gpath = pathlib.Path(BASE_GUARD)
spec = importlib.util.spec_from_file_location('ro_probe', str(gpath))
g = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = g
spec.loader.exec_module(g)
val = g.snapshot(owner=None, budget=8)
cards = val.get('cards', [])
occ = {
    'available': val.get('available') is True and len(cards) == 16,
    'reason': val.get('reason'),
    'verified_cards': sum(c.get('verified') is True for c in cards),
    'occupied_cards': [c['card'] for c in cards if c.get('foreign_pids') or c.get('identity_unverifiable_pids')],
    'occupied_pid_count': len({pid for c in cards for pid in c.get('foreign_pids', [])}),
    'unknown_pid_count': len({pid for c in cards for pid in c.get('identity_unverifiable_pids', [])}),
}
print(json.dumps({'live_experiment_procs': live_tagged[:16], 'occupancy': occ}))
"""

    def probe_host(h):
        try:
            code = 'BASE_GUARD=' + repr(agents[h]['guard']) + '\n' + probe_code
            outer = 'import subprocess\np=subprocess.run([' + repr(agents[h]['agent_python']) + ',"-S","-c",' + repr(code) + '],capture_output=True,text=True,timeout=35)\nassert p.returncode==0,p.stderr[-500:]\nprint(p.stdout)\n'
            return {'host': h, 'result': m['remote'](h, outer, 45)}
        except Exception as e:
            return {'host': h, 'error': type(e).__name__ + ': ' + str(e)[-250:]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        out['hosts'] = list(pool.map(probe_host, ['90.90.93.83', '90.90.93.86']))

    if args.get('read_archive'):
        ap = pathlib.Path(args['read_archive'])
        if ap.is_dir():
            arch_info = {}
            for fn in ('series-summary.json', 'terminal-summary.json', 'distributed-execution.json'):
                fp = ap / fn
                if fp.is_file():
                    try:
                        arch_info[fn] = json.loads(fp.read_text(encoding='utf-8'))
                    except Exception as e:
                        arch_info[fn] = {'parse_error': type(e).__name__}
            out['archive_detail'] = arch_info

    print(json.dumps(out, ensure_ascii=False))

if __name__ == '__main__':
    main()
