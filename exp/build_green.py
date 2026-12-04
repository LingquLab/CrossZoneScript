"""通过绿区现有 SSH 身份在 180 构建，返回精简结果。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件，默认无；仅接受空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key = next((p for p in (Path(context['private_key_path']).parent / 'npass_id_rsa', base / 'npass_id_rsa',
                           Path.home() / '.ssh/npass_id_rsa', Path.home() / 'npass_id_rsa') if p.is_file()), None)
    assert key is not None
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    with (base / 'exp-pr1-build-180.log').open('wb') as log:
        try:
            p = subprocess.run([context['ssh'], '-i', str(key), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                                '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=accept-new',
                                'root@141.61.54.180', 'python3 -B -'],
                               input=Path(__file__).with_name('build_remote.py').read_bytes(), env=env,
                               stdout=subprocess.PIPE, stderr=log, timeout=1400)
            log.write(p.stdout)
            report = json.loads(p.stdout)
            report.update(host='141.61.54.180', ssh_exit_code=p.returncode)
        except Exception as exc:
            report = dict(status='failed', error_type=type(exc).__name__, reason='read_saved_build_log')
    (base / 'exp-pr1-build-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    if report.get('status') == 'passed' and report.get('ssh_exit_code') == 0:
        print(json.dumps(report))
    else:
        print(json.dumps(report), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
