"""Single-variable coordinator-path diagnostic; preserve failed P4-A run."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
overlay=json.loads((HERE/'p4a-immediate32-overlay.json').read_text())
BUILD=dict(host='90.90.93.84',root='/root/deepep-build-validation/ep16-wave-p4a-e68b80e-host84-build-v1',old='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
code='BUILD='+repr(BUILD)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/'prepare_gate0_p3_host188_remote.py').read_text()
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
Path('immediate32-build.stdout.log').write_text(q.stdout);Path('immediate32-build.stderr.log').write_text(q.stderr)
try:d=json.loads(q.stdout)
except ValueError:raise AssertionError('Diagnostic build output unavailable; inspect saved logs')
assert q.returncode==0 and d['status']=='PREPARED','Diagnostic build stopped: '+json.dumps({k:d.get(k) for k in ['status','phase','error_type','checks']})[:2000]
s=(HERE/'run_host84_p4a_bs256_screen.py').read_text()
# Insert changes after the existing generator has produced the remote launcher.
needle="compile(source,'p4a-screen','exec')"
changes="""source=source.replace('780f97e3e21c4e84fe7252c6c615bdf5e824afd2','e68b80e566734de18392bc3bd81bbb49f7cce774')
source=source.replace('ep16-wave-p4a-780f97e-host84-build-v1','ep16-wave-p4a-e68b80e-host84-build-v1')
source=source.replace('measurements-p4a-screen-v1','measurements-p4a-immediate32-v1')
compile(source,'coordinator-diagnostic','exec')"""
assert s.count(needle)==1;s=s.replace(needle,changes)
exec(s,dict(__file__=str(HERE/'run_host84_p4a_bs256_screen.py'),__name__='__main__'))
