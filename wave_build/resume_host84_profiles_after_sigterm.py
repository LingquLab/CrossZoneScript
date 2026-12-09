"""Resume verified terminal pre-measurement interruption; reuse all prepared profiles."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'profile_host84_p3_p4b.py'),run_name='load_only')
code=ns['code']
old='/root/deepep-build-validation/ep16-host84-p3-p4b-stage-profile-v1'
new='/root/deepep-build-validation/ep16-host84-p3-p4b-stage-profile-v2'
assert code.count(old)==1;code=code.replace(old,new)
a=code.index(' # Finish all compiler work before measuring.')
b=code.index(" for label,REV,ABI,BUILD,mode,fm,fowners in specs:\n  parent=base/label;case=",a)
setup=''' previous=Path(OLD_ROOT)
 previous_state=json.loads((previous/'receipt.json').read_text());assert previous_state['status']=='FAIL' and previous_state['completed']==0
 prior_run=json.loads((previous/'p3-4x4-urma/plain/benchmark-receipt.json').read_text())
 assert prior_run['status']=='FAIL' and prior_run.get('active') is None
 assert all(r.get('status')=='EXITED' for r in prior_run['runs'].values())
 for label,REV,ABI,BUILD,mode,fm,fowners in specs:
  parent=base/label;parent.mkdir()
  for kind in ('plain','profile'):
   source=previous/label/kind;dest=parent/kind;dest.mkdir()
   p=json.loads((source/'prepare-receipt.json').read_text());assert p['status']=='PREPARED' and p['revision']==REV and p['plan_abi']==ABI
   assert Path(p['harness']).is_file() and Path(p['runtimes']['wave']['python']).is_file()
   cfg=json.loads((source/'config.json').read_text());cfg.update(root=str(dest),bs=256)
   p.update(root=str(dest),device_launch=False,reused_profile_from=str(source))
   (dest/'config.json').write_text(json.dumps(cfg,indent=2));(dest/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
'''
code='OLD_ROOT='+repr(old)+'\n'+code[:a]+setup+code[b:]
compile(code,'resume-profiles','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=7200)
 Path('profile-resume.stdout.log').write_text(q.stdout);Path('profile-resume.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Profile resume stopped; inspect saved evidence without replay: '+q.stdout[:3000])
 result=json.loads(q.stdout);assert result['status']=='PASS' and result['completed']==3;print(q.stdout.strip())
