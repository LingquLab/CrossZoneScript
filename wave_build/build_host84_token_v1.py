"""Compile the immutable token candidate and native binding; no device launch."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
manifest=json.loads((HERE/'token-v1-overlay.json').read_text())
build=dict(host='90.90.93.84',root='/root/deepep-build-validation/ep16-token-'+manifest['revision'][:7]+'-host84-build-v1',old='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
source=(HERE/'prepare_gate0_p3_host188_remote.py').read_text()
a="units=re.findall(r'R\"\\((.*?)\\)\"',(source/'csrc/kernels/ep/ep16_wave.hpp').read_text(),re.S);assert len(units)==2"
b="units=re.findall(r'R\"\\((.*?)\\)\"',(source/'csrc/kernels/ep/ep16_wave.hpp').read_text(),re.S);assert len(units)==2\n units+=re.findall(r'R\"\\((.*?)\\)\"',(source/'csrc/kernels/ep/ep16_token.hpp').read_text(),re.S);assert len(units)==3"
assert source.count(a)==1;source=source.replace(a,b)
source=source.replace('assert ep16_wave_plan._ABI==4;','assert ep16_wave_plan._ABI==4;assert hasattr(require_native("token build"),"prepare_ep16_token");')
# Scope is build/import only. Device validation follows only after PREPARED.
code='BUILD='+repr(build)+'\nOVERLAY='+repr(manifest)+'\n'+source
compile(code,'token-prepare','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=3400)
 Path('token-build.stdout.log').write_text(q.stdout);Path('token-build.stderr.log').write_text(q.stderr)
 try:d=json.loads(q.stdout)
 except ValueError:raise AssertionError('Token build output unavailable; inspect saved logs without replay')
 r={k:d.get(k) for k in ('status','revision','phase','error_type','checks')};r.update(host='90.90.93.84',device_launch=False,token_abi=1,wave_abi=4)
 text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or d['status']!='PREPARED':raise AssertionError('Token build stopped: '+text)
 print(text)
