"""Read saved performance stage receipts only; no remote commands."""
import json
import pathlib
import subprocess
import sys
from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
prefix = 'ep32-perf-start-'+REVISION[:12]
if pathlib.Path(prefix+'-recover.log').exists():prefix += '-recover'
path = pathlib.Path(prefix+'.log')
stages = []
if path.exists():
    for line in path.read_text(errors='replace').splitlines():
        try:row = json.loads(line)
        except json.JSONDecodeError:continue
        if 'stage' in row and 'exit' in row:stages.append([row['stage'],row['exit']])
if stages and stages[-1] == ['bs32',1]:
    request = pathlib.Path('ep32-perf-worker-read-'+REVISION[:12]+'.json')
    request.write_text(json.dumps({'bs':32,'host':0}))
    p = subprocess.run([sys.executable,str(pathlib.Path(__file__).with_name('ep32_opt_worker_tails.py')),
                        '--args-file',str(request)],capture_output=True,timeout=50)
    assert p.returncode == 0, 'Saved performance worker read failed'
    assert len(p.stdout) <= 500 and not p.stderr
    print(p.stdout.decode().strip())
    raise SystemExit(0)
prefixes = ('AssertionError','RuntimeError','OSError:','ValueError:','FileNotFoundError:',
            'TimeoutError:','subprocess.CalledProcessError:')
errors = {}
names = ['ep32-'+REVISION[:12]+'-'+phase+'.log' for phase in (('build_recover','prepare') if prefix.endswith('-recover') else ('build','prepare'))]
names += ['ep32-rdma-clock-'+REVISION[:12]+'-bs32-receipt.log']
for name in names:
    path = pathlib.Path(name)
    if not path.exists():continue
    selected = [line.strip() for line in path.read_text(errors='replace').splitlines() if line.startswith(prefixes)]
    if selected:errors[name]=selected[-1][:120]
output = json.dumps({'revision':REVISION[:12],'stages':stages,'errors':errors},separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
