"""Build the performance-only Host fix, prepare clocks, and measure BS32 once."""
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
directory = pathlib.Path(__file__).parent
steps = [('build','ep32_run_bounded_phase.py',{'phase':'build'},800),
         ('prepare','ep32_run_bounded_phase.py',{'phase':'prepare'},400),
         ('bs32','ep32_rdma_clock_case.py',{'bs':32},850)]
with pathlib.Path(prefix+'.log').open('x',encoding='utf-8') as log:
    for stage, entry, args, timeout in steps:
        request = pathlib.Path(prefix+'-'+stage+'.json')
        request.write_text(json.dumps(args))
        p = subprocess.run([sys.executable,str(directory/entry),'--args-file',str(request)],
                           capture_output=True,timeout=timeout)
        log.write(json.dumps({'stage':stage,'exit':p.returncode})+'\n')
        log.write(p.stdout.decode(errors='replace')+p.stderr.decode(errors='replace'))
        log.flush()
        assert p.returncode == 0, 'Inspect saved performance-start log; do not replay completed stages'
result = json.loads(pathlib.Path('ep32-rdma-clock-'+REVISION[:12]+'-bs32-receipt.json').read_text())
assert result['passed']
output = json.dumps(result,separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
