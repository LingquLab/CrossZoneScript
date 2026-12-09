"""Graph checks and eager-only low-overhead Wave granularity diagnosis."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=''
for key,file in [('PREPARE','prepare_ready16_wave_granularity_remote.py'),('INSTRUMENT','instrument_ready16_wave_granularity.py'),('READER','reader_ready16_wave_granularity.py'),('CHECKER','check_npu_status.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='TRANSFORM='+repr((HERE/'transform_ready16_sdk_batch_size.py').read_text())+'\n'
code+='MANIFEST='+repr(json.loads((HERE/'ready16-wave-granularity-profile-manifest.json').read_text()))+'\n'+(HERE/'gate0_process_observer.py').read_text()+'\n'+(HERE/'screen_host188_sdk_batch_size_remote.py').read_text()
compile(code,'ready16-wave-granularity-profile','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.188')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=4800)
 Path('host188-sdk-batch-size.stdout.log').write_text(q.stdout);Path('host188-sdk-batch-size.stderr.log').write_text(q.stderr)
 try:result=json.loads(q.stdout)
 except ValueError:raise AssertionError('Profile output unavailable; inspect saved state without replay')
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 if q.returncode or result['status']!='PASS':raise AssertionError('Wave granularity profiling stopped: '+text)
 assert result['completed']==10
 print(text)
