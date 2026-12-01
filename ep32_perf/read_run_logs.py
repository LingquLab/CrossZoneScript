"""Clean Git-session read-only reader for saved status JSON and remote launcher first errors."""
import pathlib, json, runpy, sys

SERIES = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/cann93-deepep-f958288f')
STATE = SERIES.parent

REMOTE_LOG_SNIPPET = r"""import pathlib, json, re
r = pathlib.Path(ROOT)
res = {'root': str(r), 'logs': []}
for p in sorted(r.rglob('launcher.log')):
    lines = p.read_text(encoding='utf-8', errors='replace').splitlines()
    errs = [l[:320] for l in lines if re.search(r'error:|AssertionError|RuntimeError|Traceback|fatal|507035|FAIL|timeout|SIGTERM|SIGKILL|mismatch', l, re.I)][:15]
    res['logs'].append({'file': str(p), 'total_lines': len(lines), 'first_errors': errs, 'tail': [l[:320] for l in lines[-20:]]})
print(json.dumps(res))
"""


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
    status_name = args.get('status_file', 'ad75-o1-vs-o1o5-perf-status.json')
    assert '/' not in status_name and '\\' not in status_name and '..' not in status_name
    sf = SERIES / status_name
    out = {'read_only': True, 'status_file': status_name, 'exists': sf.is_file()}
    if not sf.is_file():
        print(json.dumps(out, ensure_ascii=False))
        return
    st = json.loads(sf.read_text(encoding='utf-8'))
    out['status'] = st
    if args.get('fetch_failed_remote_logs', True):
        m = runpy.run_path(str(STATE / 'productfa10-performance-driver.py'))
        out['failed_run_logs'] = {}
        for row in (st.get('runs') or []):
            if row.get('task_status') != 'PASS' and row.get('root'):
                rk = row.get('run_key', row.get('label', 'run'))
                for h in ('90.90.93.83', '90.90.93.86'):
                    try:
                        out['failed_run_logs'][rk + '@' + h.split('.')[-1]] = m['remote'](
                            h, 'ROOT=' + repr(row['root']) + '\n' + REMOTE_LOG_SNIPPET, 30
                        )
                    except Exception as e:
                        out['failed_run_logs'][rk + '@' + h.split('.')[-1]] = {'error': type(e).__name__ + ': ' + str(e)[-200:]}
    text = json.dumps(out, ensure_ascii=False)
    if len(text.encode('utf-8')) > 55000:
        for v in out.get('failed_run_logs', {}).values():
            if isinstance(v, dict):
                for l in v.get('logs', []):
                    l['tail'] = l.get('tail', [])[-8:]
                    l['first_errors'] = l.get('first_errors', [])[:8]
        text = json.dumps(out, ensure_ascii=False)
    print(text)


if __name__ == '__main__':
    main()
