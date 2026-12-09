"""Strict-clock eager-only baseline/Clos comparison on idle host84."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code='SDK_PREPARE='+repr((HERE/'prepare_p3_ready16_sdk_remote.py').read_text())+'\nCANDIDATE='+repr(json.loads((HERE/'p3-ready16-sdk-candidate.json').read_text()))+'\nMANIFEST='+repr(json.loads((HERE/'p3-gate0-profile-manifest.json').read_text()))+'\nINSTRUMENT='+repr((HERE/'instrument_p3_ready_ab.py').read_text())+'\nREADER='+repr((HERE/'reader_p3_wave_ready_timeline.py').read_text())+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\nHARNESS='+repr(json.loads((HERE/'p3-topology-eager-harness.json').read_text()))+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'+(HERE/'profile_p3_ready16_sdk_remote.py').read_text()
compile(code,'native-clos-eager-screen','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=4800)
 Path('p3-topology-eager-screen.stdout.log').write_text(q.stdout);Path('p3-topology-eager-screen.stderr.log').write_text(q.stderr)
 try:result=json.loads(q.stdout)
 except ValueError:raise AssertionError('Screen output unavailable; read saved state without replay')
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or result['status']!='PASS':raise AssertionError('Native eager screening stopped: '+text)
 assert result['completed']==4
 print(text)
