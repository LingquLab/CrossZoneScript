"""Read saved performance stage receipts only; no remote commands."""
import json
import pathlib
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
