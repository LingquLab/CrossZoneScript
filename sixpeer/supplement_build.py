import concurrent.futures,json,subprocess,sys
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
p=subprocess.run([sys.executable,str(here/'build.py')],capture_output=True,text=True,timeout=1200)
Path('sixpeer-supplement-build.stdout').write_text(p.stdout);Path('sixpeer-supplement-build.stderr').write_text(p.stderr)
assert p.returncode==0,'Supplement build failed; inspect saved evidence'
build=json.loads(p.stdout)
remote=(here/'health.py').read_text()+'\nprint(json.dumps(check_cards_idle()))\n'
def probe(host):
 try:
  p=subprocess.run([*find_ssh(host),'python3 -'],input=remote,text=True,capture_output=True,timeout=60)
  assert p.returncode==0
  return {'host':host,'occupancy':json.loads(p.stdout)}
 except Exception as e:return {'host':host,'indeterminate':type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 statuses=list(pool.map(probe,['90.90.93.79','90.90.93.81','90.90.93.188']))
print(json.dumps({'build':{key:build[key] for key in ['build','cpu_wqe_test','build_path','artifacts','revision','hardware_tests_run']},'hosts':statuses}))
