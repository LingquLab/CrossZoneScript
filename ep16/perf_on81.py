"""Execute the bounded BS experiment over the authorized SSH helper."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(Path(parser.parse_args().args_file).read_text())
assert set(args) == {'batch'} and args['batch'] in (32, 64, 128)
here = Path(__file__).parent
helper = Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
assert helper.is_file()
pre = list(runpy.run_path(str(helper))['PRE']) + ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1', '-o', 'ServerAliveInterval=10']
code = 'CONFIG=' + repr(args) + '\nWORKER_SOURCE=' + repr((here / 'bench_worker.py').read_text()) + '\n' + (here / 'perf_remote.py').read_text()
log = Path('ep16-combine-perf81-BS' + str(args['batch']) + '.transport.log')
with log.open('wb') as output:
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -'], input=code.encode(), stdout=output, stderr=subprocess.STDOUT, timeout=1800)
for line in reversed(log.read_text(errors='replace').splitlines()):
    try:
        result = json.loads(line)
        break
    except ValueError:
        continue
else:
    result = {'status': 'TRANSPORT_FAILED', 'exit_code': p.returncode}
print(json.dumps(result, ensure_ascii=True))
assert p.returncode == 0, 'Performance phase failed; inspect saved receipt before any continuation'
