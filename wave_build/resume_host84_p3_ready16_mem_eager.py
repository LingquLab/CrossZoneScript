"""Strict-clock eager-only baseline/Clos comparison on idle host84."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code='GRAPH_HARNESS='+repr(json.loads((HERE/'p3-ready-graph-acceptance-harness.json').read_text()))+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\nHARNESS='+repr(json.loads((HERE/'p3-topology-eager-harness.json').read_text()))+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'+(HERE/'resume_p3_ready16_mem_eager_remote.py').read_text()
compile(code,'native-clos-eager-screen','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 read=subprocess.run([*ssh,'python3 -'],input=(HERE/'read_ready16_timeline_remote.py').read_text(),capture_output=True,text=True,timeout=120)
 Path('ready16-prior-timeline.stdout.log').write_text(read.stdout);Path('ready16-prior-timeline.stderr.log').write_text(read.stderr)
 assert read.returncode==0,'Saved timeline read stopped; no validation launched'
 prior=json.loads(read.stdout)
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=4800)
 Path('p3-topology-eager-screen.stdout.log').write_text(q.stdout);Path('p3-topology-eager-screen.stderr.log').write_text(q.stderr)
 try:result=json.loads(q.stdout)
 except ValueError:raise AssertionError('Screen output unavailable; read saved state without replay')
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or result['status']!='PASS':raise AssertionError('Native eager screening stopped: '+text)
 assert result['completed']==4
 result['remaining_handoff']=prior['partial_ready_to_first_clos_begin_us']
 result['prior_tail_columns']=prior['tail_columns'];result['prior_tail_medians']=prior['tail_medians']
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 print(text)
