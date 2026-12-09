"""Build native PUT1 Clos URMA candidate on .84; never launch devices."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
manifest=json.loads((HERE/'roce-clos-urma-overlay.json').read_text())
build=dict(host='90.90.93.84',root='/root/deepep-build-validation/ep16-native-clos-'+manifest['revision'][:7]+'-host84-build-v1',old='/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/baseline-build')
code='BUILD='+repr(build)+'\nOVERLAY='+repr(manifest)+'\n'+(HERE/'prepare_roce_clos_urma_remote.py').read_text()
compile(code,'native-clos-build','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=3400)
 Path('native-clos-build.stdout.log').write_text(q.stdout);Path('native-clos-build.stderr.log').write_text(q.stderr)
 try:d=json.loads(q.stdout)
 except ValueError:raise AssertionError('Build output unavailable; inspect saved logs without replay')
 r={k:d.get(k) for k in ('status','revision','phase','error_type','checks')};r.update(host='90.90.93.84',device_launch=False,route='native PUT1 + Clos URMA')
 text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or d['status']!='PREPARED':raise AssertionError('Native Clos build stopped: '+text)
 print(text)
