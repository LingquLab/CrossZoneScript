"""通过现有 SSH 身份执行只读依赖检查。"""
from pathlib import Path


def main():
    import argparse
    import json
    import os
    import subprocess
    import sys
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
    with (base / 'exp-pr1-build-inspect.log').open('wb') as log:
        p = subprocess.run([context['ssh'], '-i', str(key), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                            '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=accept-new',
                            'root@141.61.54.180', 'python3 -B -'],
                           input=Path(__file__).with_name('inspect_build_remote.py').read_bytes(), env=env,
                           stdout=subprocess.PIPE, stderr=log, timeout=120)
        log.write(p.stdout)
    if p.returncode:
        print(json.dumps(dict(status='failed', reason='read_saved_inspection_log', exit_code=p.returncode)), file=sys.stderr)
        raise SystemExit(1)
    report = json.loads(p.stdout)
    assert report['inspection_complete'] and report['read_only']
    print(json.dumps(report))


if __name__ == '__main__':
    main()
