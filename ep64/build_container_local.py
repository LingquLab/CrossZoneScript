import json
from pathlib import Path
import shlex
import subprocess
import sys

from deploy_build import PREPARE
from preflight import Gateway


def main():
    source_root = '/share/tilexr-t4-bd222c03'
    build_root = '/tmp/tilexr-t4-bd222c03'
    script = PREPARE.replace(source_root, build_root)
    old = "root = Path('/tmp/tilexr-t4-bd222c03')\narchive = root / 'source.tar.gz'"
    new = "root = Path('/tmp/tilexr-t4-bd222c03')\nroot.mkdir(exist_ok=True)\narchive = Path('/share/tilexr-t4-bd222c03/source.tar.gz')"
    assert script.count(old) == 1, 'BUILD_SCRIPT_CONTRACT_CHANGED'
    script = script.replace(old, new)
    compile(script, '<container-local-build>', 'exec')
    with Gateway() as gateway:
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', script])
        try:
            result = gateway.run('7.248.102.57', command, timeout=655)
        except subprocess.TimeoutExpired:
            sys.exit('BUILD_STATE_REQUIRES_CHECK')
    state = Path.cwd() / 'ep64-t4'
    (state / 'local-build.stdout').write_bytes(result.stdout)
    (state / 'local-build.stderr').write_bytes(result.stderr)
    if result.returncode:
        sys.exit('CONTAINER_LOCAL_BUILD_FAILED\n' + result.stderr.decode('utf-8', 'replace')[-2800:])
    report = json.loads(result.stdout)
    assert report['result'] == 'CPU_BUILD_OK'
    print(json.dumps(report))


if __name__ == '__main__':
    main()
