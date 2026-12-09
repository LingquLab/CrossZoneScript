"""Read first baseline failure and prior sixteen-replica handoff timing."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 reports=[]
 for entry in ('read_ready16_accept_failure_remote.py','read_ready16_timeline_remote.py'):
  q=subprocess.run([*ssh,'python3 -'],input=(HERE/entry).read_text(),capture_output=True,text=True,timeout=120)
  Path(entry+'.stdout.log').write_text(q.stdout);Path(entry+'.stderr.log').write_text(q.stderr)
  assert q.returncode==0,'Saved evidence read failed'
  reports.append(json.loads(q.stdout))
 out=reports[0];prior=reports[1]
 out['remaining_handoff']=prior['partial_ready_to_first_clos_begin_us']
 out['timeline_columns']=prior['columns'];out['timeline_first_last']=[prior['wave_medians'][0],prior['wave_medians'][-1]]
 text=json.dumps(out,separators=(',',':'));assert len(text.encode())<=4096;print(text)
