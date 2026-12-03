"""Build and run a stand-alone device comparison for the pinned EP16 planning kernel."""
import io
import json
import tarfile

from run import HERE, TOOLKIT, ssh

ROOT = '/root/ubx-ep16-hybrid-e707d85dcfde'
LOG = 'ep16-plan-probe-green.log'
PROBE = ROOT + '/plan-probe'
bundle = io.BytesIO()
with tarfile.open(fileobj=bundle, mode='w:gz') as archive:
    for file in (HERE/'plan_probe').iterdir():
        archive.add(file, arcname=file.name)
stage = ssh(['bash','-c','mkdir "$1" && tar -xzf - -C "$1"','bash',PROBE],
            LOG, timeout=45, data=bundle.getvalue())
if stage.returncode:
    print(json.dumps(dict(stage_exit=stage.returncode)))
    raise SystemExit(0)
owner = (HERE/'run_remote.py').read_text().split('\nroot = Path(sys.argv[1])',1)[0]
owner = owner.replace('pool.map(device_occupants, range(16))','pool.map(device_occupants, (0,))')
runner = r'''
root=Path(sys.argv[1])
probe=root/'plan-probe'
build=probe/'build'
source=root/'source/dispatch/dispatch-release'
commands=[['cmake','-S',str(probe),'-B',str(build),'-DRELEASE='+str(source)],
          ['cmake','--build',str(build),'-j','4']]
with (probe/'build.log').open('wb') as log:
    for argv in commands:
        result=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=100)
        if result.returncode:
            lines=(probe/'build.log').read_text(errors='replace').splitlines()
            errors=[x.replace(str(root),'<run>')[:220] for x in lines if 'error:' in x or 'CMake Error' in x][:4]
            print(json.dumps(dict(build_exit=result.returncode,errors=errors)))
            raise SystemExit(0)
active=occupants()
cleanup=clear_occupants(active,follow_original_pids=True) if active else {}
assert not occupants()
result=subprocess.run([str(build/'probe'),str(build/'probe.o'),str(root/'fixtures/ep16')],
                      capture_output=True,text=True,timeout=70)
(probe/'worker.log').write_text(result.stdout+result.stderr)
lines=[x for x in result.stdout.splitlines() if x.startswith(('VERIFIED ','MISMATCH ','SUMMARY '))]
errors=[x for x in result.stderr.splitlines() if re.fullmatch(r'[a-z ]+: -?[0-9]+',x)]
print(json.dumps(dict(exit=result.returncode,result=lines[:14],errors=errors[-3:],cleanup=cleanup)))
'''
env = 'source "$1" >/dev/null 2>&1 && exec python3 - "$2"'
run = ssh(['bash','-c',env,'bash',TOOLKIT,ROOT],LOG,timeout=310,data=(owner+'\n'+runner).encode())
print(json.dumps(json.loads(run.stdout),separators=(',',':')) if run.returncode==0
      else json.dumps(dict(probe_exit=run.returncode)))
