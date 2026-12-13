"""Build the fixed observer sweep candidate, then perform the authorized reboot once."""
import argparse,json,subprocess,sys
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
a=json.loads(p.parse_args().args_file.read_text())
assert a=={'host':'root@90.90.93.79','revision':'189b810f79cfac943888794cf66b261feaa498e7'}
root=Path(__file__).parent
steps=[('build',root/'shared24/observer_stage.py',dict(a,qualification='',tail_diagnostics=True,sq_diagnostics=False)),
       ('reboot',root/'observer_reboot79.py',dict(host=a['host'],request_id='server79-observer-sweep-reboot-1'))]
results={}
for name,script,args in steps:
 path=Path('observer-prepare-'+name+'.args.json');path.write_text(json.dumps(args))
 result=subprocess.run([sys.executable,str(script),'--args-file',str(path.resolve())],capture_output=True,timeout=2000 if name=='build' else 700)
 Path('observer-prepare-'+name+'.stdout').write_bytes(result.stdout)
 Path('observer-prepare-'+name+'.stderr').write_bytes(result.stderr)
 if result.returncode:
  print(json.dumps(dict(phase=name,exit_code=result.returncode,evidence='observer-prepare-'+name)))
  raise SystemExit(10)
 results[name]=json.loads(result.stdout)
print(json.dumps(results,separators=(',',':')))
