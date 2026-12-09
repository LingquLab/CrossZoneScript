"""Two adjacent controls and bounded timeline diagnostics on host84 only."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'profile_host84_p3_p4b.py'),run_name='load_only')
old=ns['code'];cut=old.index('\nimport contextlib,io,json,sys,types')
values={};exec(old[:cut],values)
values['INSTRUMENT']=(HERE/'instrument_wave_timeline.py').read_text()
values['READER']=(HERE/'wave_timeline_reader.py').read_text()
values['ANALYZER']=(HERE/'summarize_wave_timeline.py').read_text()
prep=values['PREPARE_PROFILE']
needle="ns={};exec(INSTRUMENT,ns);after=ns['instrument'](before);kernel.write_text(after)"
assert prep.count(needle)==1
prep=prep.replace(needle,needle+";transport.write_text(ns['instrument_transport'](transport.read_text()))")
prep=prep.replace('profile_schema=3','profile_schema=4').replace('profile_record_bytes=416','profile_record_bytes=1408')
values['PREPARE_PROFILE']=prep
remote=old[cut:].replace('ep16-host84-p3-p4b-stage-profile-v1','ep16-host84-wave-timeline-v1').replace('planned=3','planned=2')
a=remote.index('specs=');b=remote.index('\ntry:',a)
specs=ast.literal_eval(remote[a+6:b]);specs=[specs[0],specs[2]]
remote=remote[:a]+'specs='+repr(specs)+remote[b:]
a=remote.index("  columns=['duration'");b=remote.index("  state['columns']=columns;",a)
remote=remote[:a]+"  compact={k:result[k] for k in ('case','revision','plain_us','instrumented_us','ratio','jettys','wave_medians','mem_core0_publish_medians')}\n  columns=result['columns']\n"+remote[b:]
remote=remote.replace("state['accounting']='Inclusive per-core medians; overlapping fields/cores cannot be summed. Issue times are not DMA execution. Plain/profile are separate runs; 20 samples are screening only.'", "state['accounting']='Within-rank times relative to earliest core entry, median over 16 ranks x 4 retained epochs. Group completion observations are upper bounds at existing synchronization points, not exact completion. Send return is not remote arrival. Stage overlaps cannot be summed; plain/profile are separate runs.'")
code=''
for k in ('CHECKER','COMPACT','OBSERVER','INSTRUMENT','ANALYZER','DIAGNOSTICS','RUNNER','PREPARE_PROFILE','READER','MANIFESTS'):code+=k+'='+repr(values[k])+'\n'
code+=remote
compile(code,'timeline-remote','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=7200)
 Path('timeline.stdout.log').write_text(q.stdout);Path('timeline.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Timeline diagnostic stopped; preserve evidence: '+q.stdout[:3000])
 d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==2;print(q.stdout.strip())
