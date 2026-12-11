"""Restore only the execution mode of the task-owned, byte-identical clock calibrator copy."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat

root=Path('/root/ubx-ep16-hybrid-ccfe74629aad')
build=Path('/root/ubx-ep16-urma-3cd06b0f40d2/baseline-host-build')
provenance=json.loads((build/'baseline-host-provenance.json').read_text())
assert provenance['private_provider_revision']=='3cd06b0f40d222adcddae35a2205113fde7219be'
assert provenance['baseline_revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
for name,expected in provenance['retained_artifacts'].items():
    assert hashlib.sha256((build/name).read_bytes()).hexdigest()==expected
    assert hashlib.sha256((root/'dispatch-build'/name).read_bytes()).hexdigest()==expected
assert hashlib.sha256((build/'ubx_dispatch_hardware_ep16').read_bytes()).hexdigest()==provenance['host_sha256']
receipt=json.loads((root/'bs512-full-rdma31.5-13-receipt.json').read_text())
assert receipt['phase']=='clock calibration' and receipt['clock_models']==0
assert receipt['verified_rounds_per_rank']==[0]*16 and 'PermissionError' in receipt['error']
assert not (root/'bs512-full-rdma31.5-14').exists(),'attempt14 already exists; do not replay'
source=root/'dispatch-build/ubx_clock_calibrate';target=build/'ubx_clock_calibrate'
assert source.is_file() and target.is_file() and not target.is_symlink()
assert os.access(source,os.X_OK)
before=stat.S_IMODE(target.stat().st_mode)
shutil.copymode(source,target)
after=stat.S_IMODE(target.stat().st_mode)
assert after==stat.S_IMODE(source.stat().st_mode) and os.access(target,os.X_OK)
expected=provenance['retained_artifacts']['ubx_clock_calibrate']
assert hashlib.sha256(target.read_bytes()).hexdigest()==expected
row={'target':str(target),'mode_before':oct(before),'mode_after':oct(after),'sha256':expected,'recompiled':False}
(build/'calibrator-permission-repair.json').write_text(json.dumps(row))
print(json.dumps(row,separators=(',',':')))
