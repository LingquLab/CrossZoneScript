"""Reuse accepted b999528 kernel; apply pinned 615d399 profiler-name fix only."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'measure_host84_token_v1.py'),run_name='load_only')
code=ns['code'].replace('measurements-token-b999528-screen-v1','measurements-token-b999528-screen-v2')
a="exec(DIAGNOSTICS,dict(root=case_root,p=p))"
b=r'''exec(DIAGNOSTICS,dict(root=case_root,p=p))
  entry=Path(p['harness']);harness=entry.read_text()
  old='                       "ep16_wave" if wave is not None else "combine_put_jit"))'
  new='                       "ep16_token" if args.combine_version == "token-4x4" else\n'+old
  assert harness.count(old)==1;harness=harness.replace(old,new);compile(harness,str(entry),'exec');entry.write_text(harness)
  p['harness_revision']='615d399ec044b158615ff8e5ecdb39b2e33135ae'
  (case_root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))'''
assert code.count(a)==1;code=code.replace(a,b)
a="result['error_type']=state.get('error_type')"
b=a+"\n result['kernel_revision']='b999528d4819e70e0c5b3329da2e710f85d50410'\n result['harness_revision']='615d399ec044b158615ff8e5ecdb39b2e33135ae'"
assert code.count(a)==1;code=code.replace(a,b)
compile(code,'fixed-token-event-screen','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=7200)
 Path('token-fixed-events.stdout.log').write_text(q.stdout);Path('token-fixed-events.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Token event-fixed screening stopped; preserve evidence: '+q.stdout[:3000])
 d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==2;print(q.stdout.strip())
