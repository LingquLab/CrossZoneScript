"""在测试控制器中训练16卡MTE冻结时钟模型；不修改算子、系统时钟或共享服务。"""
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace

root=Path(sys.argv[1]);trial=sys.argv[2]
sys.path.insert(0,str(root/'source/dispatch/dispatch-release/tests/hardware'))
from clock_calibration import calibrate_local

output=root/('operator-full-'+trial+'-calibration')
output.mkdir(exist_ok=False)
deps=Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79')
while True:
    with socket.socket() as first,socket.socket() as second:
        first.bind(('127.0.0.1',0));port=first.getsockname()[1]
        if port+208>65535:continue
        try:second.bind(('127.0.0.1',port+208))
        except OSError:continue
        break
nics=sorted(path.name for path in Path('/sys/class/infiniband').iterdir() if path.name.startswith('hrn5_'))
assert len(nics)==8,'unexpected NIC inventory'
args=SimpleNamespace(output=output,build=root/'clock-build',clock_install=deps/'clock-install',
    devices=list(range(16)),port=port)
calibrate_local(args,[nics[rank//2] for rank in range(16)])
models=sorted(args.clock_models.glob('local*.model'))
assert len(models)==16
print(json.dumps(dict(calibrated=True,models=16,directory=str(args.clock_models))))
