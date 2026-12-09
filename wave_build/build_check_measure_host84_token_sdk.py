"""SDK action candidate: build, exact replay acceptance, strict-clock screening."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
prepare=runpy.run_path(str(HERE/'build_host84_token_v1.py'),run_name='load_only')
rev='83c422c5b22f784a7ff420add710747e95d8b762';assert prepare['manifest']['revision']==rev
old='b999528d4819e70e0c5b3329da2e710f85d50410'
check=runpy.run_path(str(HERE/'check_host84_token_v1.py'),run_name='load_only')['code'].replace(old,rev).replace('b999528','83c422c')
measure=runpy.run_path(str(HERE/'measure_host84_token_v1.py'),run_name='load_only')['code'].replace(old,rev).replace('b999528','83c422c')
# The candidate already contains the profiler-name fix; no private patch needed.
assert 'EXPECTED_ABI=4' in measure and '--require-clock-alignment' in measure
code='STAGES='+repr([('build',prepare['code']),('exact-replay-check',check),('kernel-screen',measure)])+r'''
import contextlib,io,json
for label,script in STAGES:
 capture=io.StringIO();exit_code=0
 with contextlib.redirect_stdout(capture):
  try:exec(compile(script,label,'exec'),{})
  except SystemExit as exc:exit_code=exc.code
 text=capture.getvalue()
 try:result=json.loads(text)
 except ValueError:raise AssertionError('Invalid saved stage report: '+label)
 if exit_code or result.get('status') not in ('PREPARED','PASS'):
  result['pipeline_stage']=label
  output=json.dumps(result,separators=(',',':'));assert len(output.encode())<=4096
  print(output);raise SystemExit(1)
 if label=='kernel-screen':
  result['kernel_revision']='83c422c5b22f784a7ff420add710747e95d8b762'
  result['transport']='aclshmemx_udma_qp_put_nbi: RO defer + SO submit'
  result['exact_replay_acceptance']='BS256/512,16 ranks,6 signed replays each'
  output=json.dumps(result,separators=(',',':'));assert len(output.encode())<=4096
  print(output)
'''
compile(code,'sdk-action-pipeline','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=8400)
 Path('sdk-pipeline.stdout.log').write_text(q.stdout);Path('sdk-pipeline.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('SDK action pipeline stopped; preserve evidence: '+q.stdout[:3500])
 d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==2;print(q.stdout.strip())
