"""Release explicitly authorized NPU workloads, then run baseline performance."""
import json
import pathlib
import subprocess
import sys
from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
prior = json.loads(pathlib.Path('ep32-baseline-b776d5d-control-bs32-receipt.json').read_text())
assert prior['passed'] is False
prefix = 'ep32-baseline-after-cleanup-'+REVISION[:12]
directory = pathlib.Path(__file__).parent
with pathlib.Path(prefix+'.log').open('xb') as log:
    for label, entry, args, timeout in (
        ('cleanup','ep32_clear_npu_workloads.py',{'attempt':2},300),
        ('performance','ep32_perf_baseline.py',{'bs':32,'attempt':2},850)):
        request = pathlib.Path(prefix+'-'+label+'.json')
        request.write_text(json.dumps(args))
        p = subprocess.run([sys.executable,str(directory/entry),'--args-file',str(request)],
                           capture_output=True,timeout=timeout)
        log.write(json.dumps({'stage':label,'exit':p.returncode}).encode()+b'\n'+p.stdout+p.stderr)
        log.flush()
        assert p.returncode == 0, 'Inspect saved baseline recovery stage; do not replay cleanup'
receipt = json.loads(pathlib.Path('ep32-baseline-b776d5d-control-02-bs32-receipt.json').read_text())
assert receipt['passed']
output = json.dumps(receipt,separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
