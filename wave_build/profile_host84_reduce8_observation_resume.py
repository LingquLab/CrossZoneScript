"""Graph checks and eager-only low-overhead Wave granularity diagnosis."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=''
for key,file in [('PREPARE','prepare_ready16_wave_granularity_remote.py'),('INSTRUMENT','instrument_ready16_wave_granularity.py'),('READER','reader_ready16_wave_granularity.py'),('CHECKER','check_npu_status.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='INSTRUMENT += '+repr('\n'+(HERE/'extend_reduce8_observation_trace.py').read_text())+'\n'
code+='MANIFEST='+repr(json.loads((HERE/'ready16-wave-granularity-profile-manifest.json').read_text()))+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'+(HERE/'profile_reduce8_observation_resume_remote.py').read_text()
compile(code,'ready16-wave-granularity-profile','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=4800)
 Path('reduce8-observation-resume.stdout.log').write_text(q.stdout);Path('reduce8-observation-resume.stderr.log').write_text(q.stderr)
 try:result=json.loads(q.stdout)
 except ValueError:raise AssertionError('Profile output unavailable; inspect saved state without replay')
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or result['status']!='PASS':raise AssertionError('Wave granularity profiling stopped: '+text)
 assert result['completed']==2
 print(text)
