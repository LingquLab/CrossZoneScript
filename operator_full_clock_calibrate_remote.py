"""Run fresh MTE calibration, retain models/logs, and reject an existing trial."""
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace

root = Path(sys.argv[1]);trial = sys.argv[2]
assert not (root/('operator-full-'+trial)).exists(), 'existing full trial'
output = root/('operator-full-'+trial+'-clock')
output.mkdir(exist_ok=False)
sys.path.insert(0, str(root/'source/dispatch/dispatch-release/tests/hardware'))
from clock_calibration import calibrate_local

# MTE calibrator uses domain6 relative to its explicit bootstrap port.
while True:
    with socket.socket() as base, socket.socket() as domain:
        base.bind(('127.0.0.1', 0));port = base.getsockname()[1]
        if port < 209 or port+6 > 65535:
            continue
        try:
            domain.bind(('127.0.0.1', port+6))
        except OSError:
            continue
        break
args = SimpleNamespace(output=output, build=root/'dispatch-build',
                       clock_install=Path(sys.argv[3]), devices=list(range(16)), port=port-208)
# 校准使用业务控制器固定的同一份物理设备到网卡映射。
nics=json.loads(sys.argv[4]) if len(sys.argv)>4 else []
nics=nics or ['hrn5_'+str(device//2) for device in args.devices]
assert len(nics)==16
calibrate_local(args,nics)
models = []
for rank in range(16):
    fields = (args.clock_models/f'local{rank}.model').read_text().split()
    assert len(fields) == 13 and fields[0] == 'ubx-clock-v1'
    assert fields[1] == '3c7195b5fc8bc1584fcb05f891bc32d07e359dff'
    assert int(fields[2]) == rank and int(fields[3]) == 2
    models.append(dict(rank=rank, state=int(fields[3]), samples=int(fields[9])))
print(json.dumps(dict(clock_calibrated=True, directory=str(args.clock_models), models=models)), flush=True)
