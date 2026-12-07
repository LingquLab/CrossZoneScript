"""将固定版本的验证脚本送入既有独立目录，前台运行一个可续接的验证阶段。"""
import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
root, phase = args['root'], args['phase']
assert re.fullmatch(r'/.*/tilexr-sentinel-ub\.[A-Za-z0-9]+', root)
assert phase in ('correctness', 'perf')
key = Path(args['key'])
assert key.is_file()
ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15', '-i', str(key),
       '-p', str(args['port']), args['user'] + '@' + args['host']]
workspace = Path(tempfile.mkdtemp(prefix='sentinel-execute-', dir=Path.cwd())).resolve()
try:
    with (workspace / 'driver.log').open('wb') as errors:
        for name in ('validate.py', 'ranks.py'):
            with (Path(__file__).parent / name).open('rb') as source:
                subprocess.run([*ssh, 'cat > ' + shlex.quote(root + '/' + name)], stdin=source,
                               stdout=subprocess.DEVNULL, stderr=errors, timeout=40, check=True)
        command = ('source /usr/local/Ascend/ascend-toolkit/set_env.sh && ' +
                   shlex.join(['python3', root + '/validate.py', root, phase]))
        result = subprocess.run([*ssh, command], capture_output=True, timeout=1350)
        errors.write(result.stderr)
    if result.returncode:
        detail = result.stderr.decode('utf-8', errors='replace')[-1200:]
        print(json.dumps({'root': root, 'phase': phase, 'exit': result.returncode, 'detail': detail}), file=sys.stderr)
        raise SystemExit(1)
    summary = json.loads(result.stdout.decode('utf-8').splitlines()[-1])
    (workspace / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary))
except (OSError, ValueError, subprocess.SubprocessError) as error:
    print(json.dumps({'root': root, 'phase': phase, 'error': type(error).__name__}), file=sys.stderr)
    raise SystemExit(1) from None
