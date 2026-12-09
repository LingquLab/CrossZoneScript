"""Build scalar-operand fix then local-only exact diagnostic; stop on failure."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
build=runpy.run_path(str(HERE/'build_host84_token_v1.py'),run_name='load_only')
local=runpy.run_path(str(HERE/'check_host84_token_local_only.py'),run_name='load_only')['code']
rev='b999528d4819e70e0c5b3329da2e710f85d50410'
assert build['manifest']['revision']==rev
local=local.replace('739850c38e55676057e8f68546634216f5b00044',rev).replace('739850c','b999528')
code='PREPARE_CODE='+repr(build['code'])+'\nLOCAL_CODE='+repr(local)+r'''
import contextlib,io,json
capture=io.StringIO()
with contextlib.redirect_stdout(capture):
 try:exec(compile(PREPARE_CODE,'prepare','exec'),{})
 except SystemExit:pass
prepared=json.loads(capture.getvalue())
if prepared['status']!='PREPARED':
 print(json.dumps({k:prepared.get(k) for k in ('status','phase','error_type','checks')}));raise SystemExit(1)
exec(compile(LOCAL_CODE,'local-check','exec'),{})
'''
compile(code,'build-check-scalar','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=5000)
 Path('scalar-build-check.stdout.log').write_text(q.stdout);Path('scalar-build-check.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Scalar fix build/local check stopped; preserve evidence: '+q.stdout[:3000])
 d=json.loads(q.stdout);assert d['status']=='PASS';print(q.stdout.strip())
