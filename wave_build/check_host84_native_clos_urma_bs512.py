"""Run prepared native Clos URMA BS512-only device correctness on idle .84."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'+(HERE/'check_native_clos_urma_bs512_remote.py').read_text()
compile(code,'native-clos-device-check','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
 Path('native-clos-check.stdout.log').write_text(q.stdout);Path('native-clos-check.stderr.log').write_text(q.stderr)
 try:result=json.loads(q.stdout)
 except ValueError:raise AssertionError('Check output unavailable; read saved state without replay')
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or result['status']!='PASS':raise AssertionError('Native Clos acceptance stopped: '+text)
 assert result['completed']==1
 print(text)
