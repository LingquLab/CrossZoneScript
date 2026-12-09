"""Build actual W16 admission candidate, then eager-only same-host wave sweep."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
overlay=json.loads((HERE/'ready16-sdk-w16-source-overlay.json').read_text())
build=dict(host='90.90.93.84',root='/root/deepep-build-validation/ep16-ready16-sdk-w16-'+overlay['revision'][:7]+'-build-v1',old='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
code='BUILD_META='+repr(build)+'\nOVERLAY='+repr(overlay)+'\nGENERIC='+repr((HERE/'prepare_gate0_p3_host188_remote.py').read_text())+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\nHARNESS='+repr(dict(kernel_revision=overlay['revision'],harness_base_revision=overlay['revision'],files={}))+'\n'+(HERE/'gate0_process_observer.py').read_text()
code+='\n'+r"""
import contextlib,io,json
capture=io.StringIO()
with contextlib.redirect_stdout(capture):
 try:exec(GENERIC,dict(BUILD=BUILD_META,OVERLAY=OVERLAY))
 except SystemExit:pass
prepared=json.loads(capture.getvalue())
if prepared['status']!='PREPARED':
 result={k:prepared.get(k) for k in ('status','revision','phase','error_type','checks')}
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text);raise SystemExit(1)
"""+'\n'+(HERE/'screen_ready16_sdk_waves_remote.py').read_text()
compile(code,'ready16-sdk-w16-build-screen','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=4800)
 Path('ready16-w16-build-screen.stdout.log').write_text(q.stdout);Path('ready16-w16-build-screen.stderr.log').write_text(q.stderr)
 try:result=json.loads(q.stdout)
 except ValueError:raise AssertionError('Build/screen output unavailable; inspect saved state without replay')
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or result['status']!='PASS':raise AssertionError('Ready16 wave screening stopped: '+text)
 assert result['completed']==5
 print(text)
