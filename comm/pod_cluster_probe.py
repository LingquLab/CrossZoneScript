"""Check the eight documented POD hosts concurrently without device allocation."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'urma'))
from native_ssh_probe import probe, read_credentials


def main(args):
    path = Path(args['credential_file'])
    raw = path.read_bytes()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('gb18030')
    hosts, section = [], ''
    for line in text.splitlines():
        if '【' in line:
            section = line
        if 'POD' in section.upper():
            hosts.extend(re.findall(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])', line))
    assert len(hosts) == 8 and len(set(hosts)) == 8, 'POD_HOST_COUNT_INVALID'
    for host in hosts:
        read_credentials(str(path), host)

    def one(item):
        index, host = item
        try:
            result = probe(dict(host=host, credential_file=str(path)))
            env = result['environment']
            return dict(node=index, host=host, status=result['status'], devices=env.get('devices'),
                        all_eight_idle=env.get('all_eight_idle', False),
                        toolkits=[dict(root=t['root'], versions=t['versions']) for t in env.get('toolkits', [])],
                        container_toolchains=env.get('container_toolchains', []), containers=env.get('containers', []))
        except Exception as exc:
            reason = str(exc) if re.fullmatch(r'[A-Z_]{1,80}', str(exc)) else type(exc).__name__
            return dict(node=index, host=host, status='INDETERMINATE', error_type=type(exc).__name__, reason=reason, all_eight_idle=False)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(one, enumerate(hosts)))
    report = dict(scope='collect bounded per-node diagnostic observations; no readiness PASS or kernel launch',
                  nodes=rows, all_64_idle=all(r['all_eight_idle'] for r in rows))
    saved = Path.cwd() / 'comm-compile-d19cb3633279' / 'summary.json'
    if saved.is_file():
        previous = json.loads(saved.read_text(encoding='utf-8'))
        report['saved_compile'] = {k:previous.get(k) for k in ('revision','status','failure_stage','error_type','remote_root','remote')}
    Path(args['__result_file'] if '__result_file' in args else 'pod-cluster-readiness.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    # Completion means all eight observations were collected, including explicit failures.
    # Readiness is represented solely by each node state and all_64_idle.
    return 0 if len(rows) == 8 else 2


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--args-file', required=True)
    args = json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    raise SystemExit(main(args))
