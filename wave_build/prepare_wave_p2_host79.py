"""Build P2 CANN kernels and native ABI3 runtime; never launch an NPU."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
overlay=json.loads((HERE/'p2-source-overlay.json').read_text())
build=dict(host='90.90.93.79',root='/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host79-v1',old='/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host79-bs256-v1')
code='BUILD='+repr(build)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/'prepare_wave_p2_remote.py').read_text()
q=subprocess.run([*find_ssh(build['host']),'python3 -'],input=code,capture_output=True,text=True,timeout=2100)
Path('p2-build.stdout.log').write_text(q.stdout)
Path('p2-build.stderr.log').write_text(q.stderr)
assert q.returncode==0,'P2 build failed or incomplete; read saved receipt and compiler logs without rebuilding'
d=json.loads(q.stdout)
assert d['status']=='PREPARED' and d['plan_abi']==3 and d['device_launch'] is False
report={k:d[k] for k in ('status','root','host','revision','plan_abi','device_launch','checks','cann','phase')}
report['wave']=d['runtimes']['wave']
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
