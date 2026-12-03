"""读取两台机器已保存的 MC2 安装证据，仅返回有界摘要。"""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys


def main():
    base = Path.cwd()
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text())
    code = Path(__file__).with_name('diagnose_mc2_install_remote.py').read_bytes()
    def inspect(host):
        command = [context['ssh'], '-i', context['private_key_path'], '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                   '-o', 'ConnectTimeout=15', 'root@' + host, '/usr/bin/python3.11 -B -']
        with (base / ('green-mc2-install-inspect-' + host + '.log')).open('wb') as log:
            completed = subprocess.run(command, input=code, stdout=subprocess.PIPE, stderr=log, timeout=90)
        assert completed.returncode == 0, 'remote_inspection_failed'
        return dict(host=host, **json.loads(completed.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(inspect, context['hosts']))
    (base / 'green-mc2-install-timeout-inspection.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps(dict(hosts=results)))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(stage='inspect_install_timeout', error_type=type(exc).__name__)), file=sys.stderr)
        raise SystemExit(1)
