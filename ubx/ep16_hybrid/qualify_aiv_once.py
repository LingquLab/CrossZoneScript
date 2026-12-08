"""Run and retain one installed HCCL Test qualification per fixed 16-device AIV environment."""
import argparse
import json
from pathlib import Path
import shlex

from run import HERE, TOOLKIT, ssh

REMOTE = r'''
import datetime
import hashlib
import json
from pathlib import Path
import re

assert sys.argv[1]=='16'
tool=(Path(sys.argv[2]).parent/'tools/hccl_test/bin/all_reduce_test').resolve()
assert tool.is_file()
mpi=None
for prefix in (Path('/usr/local/mpi/mpich'),Path('/usr/local/mpich-3.2.1')):
    for name in ('mpiexec','mpirun'):
        executable=prefix/'bin'/name
        if executable.is_file() and (prefix/'lib/libmpi.so.12').is_file():
            mpi=(prefix,executable)
            break
    if mpi:
        break
assert mpi, 'existing matching MPICH launcher unavailable'
prefix,launcher=mpi
environment=os.environ.copy()
environment['PATH']=str(prefix/'bin')+os.pathsep+environment.get('PATH','')
environment['LD_LIBRARY_PATH']=str(prefix/'lib')+os.pathsep+environment.get('LD_LIBRARY_PATH','')
environment.pop('ASCEND_VISIBLE_DEVICES',None)
environment.pop('ASCEND_RT_VISIBLE_DEVICES',None)
help_result=subprocess.run([str(tool),'-h'],env=environment,capture_output=True,text=True,timeout=15)
assert help_result.returncode==0 and 'aiv_only' in help_result.stdout+help_result.stderr
version=Path('/usr/local/Ascend/driver/version.info').read_text()
provenance=dict(host=socket.gethostname(),devices=list(range(16)),topology='single-node-16P',
                accelerator='aiv_only',tool=str(tool),tool_sha256=hashlib.sha256(tool.read_bytes()).hexdigest(),
                driver_version_info=version,toolkit=sys.argv[2],mpi=str(launcher),
                mpi_library_sha256=hashlib.sha256((prefix/'lib/libmpi.so.12').read_bytes()).hexdigest())
fingerprint=hashlib.sha256(json.dumps(provenance,sort_keys=True).encode()).hexdigest()[:20]
root=Path('/root/ubx-hccl-qualification')/fingerprint
root.mkdir(parents=True,exist_ok=True)
record=root/'record.json'
if record.is_file():
    previous=json.loads(record.read_text())
    previous['reused']=True
    print(json.dumps(previous,separators=(',',':')))
    raise SystemExit(0 if sys.argv[3]=='status' or previous['passed'] else 1)
# Existing claim without a result is not permission to repeat an unknown prior run.
claim=root/'claim.json'
if sys.argv[3]=='status':
    print(json.dumps(dict(record=str(record),record_exists=False,claimed=claim.is_file(),workload_started=False)))
    raise SystemExit(0)
with claim.open('x') as stream:
    json.dump(dict(provenance=provenance,started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat()),stream)
active=occupants()
cleanup=dict(term_sent=0,kill_sent=0)
if active:
    cleanup=clear_occupants(active,follow_original_pids=True)
assert not occupants(), 'qualification devices remain occupied'

wrapper='"$@"; code=$?; printf "\\nUBX_HCCL_RANK_EXIT %s %s\\n" "$PMI_RANK" "$code"; exit "$code"'
command=[str(launcher),'-launcher','fork','-n','16','-outfile-pattern',str(root/'rank%r.out'),
         '-errfile-pattern',str(root/'rank%r.err'),'bash','-c',wrapper,'hccl-rank',str(tool),
         '-p','16','-b','8K','-e','1M','-f','2','-d','fp32','-o','sum','-w','1','-n','3','-c','1','-a','aiv_only']
(root/'command.json').write_text(json.dumps(command))
timed_out=False
with (root/'launcher.log').open('wb') as stream:
    process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,env=environment,
                             cwd=tool.parent.parent,start_new_session=True)
    try:
        exit_code=process.wait(timeout=240)
    except subprocess.TimeoutExpired:
        timed_out=True
        os.killpg(process.pid,signal.SIGTERM)
        try:
            exit_code=process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL)
            exit_code=process.wait(timeout=5)
ranks=[]
for rank in range(16):
    paths=[root/f'rank{rank}.out',root/f'rank{rank}.err']
    body='\n'.join(path.read_text(errors='replace') for path in paths if path.is_file())
    markers=re.findall(r'UBX_HCCL_RANK_EXIT (\d+) (-?\d+)',body)
    status=int(markers[-1][1]) if markers and int(markers[-1][0])==rank else None
    successes=[line.strip()[-220:] for line in body.splitlines()
               if re.search(r'^\s*\d+\s+.*\bsuccess\b',line,re.I)]
    failures=[line.strip()[-220:] for line in body.splitlines()
              if re.search(r'return_err|return err|retcode\s*[:=]\s*[1-9]|check.*(?:fail|error)|This is an error|HCCL.*failed',line,re.I)]
    ranks.append(dict(rank=rank,exit=status,success_rows=len(successes),
                      correctness_examples=successes[-2:],errors=failures[-3:]))
passed=(exit_code==0 and not timed_out and all(row['exit']==0 and not row['errors'] for row in ranks)
        and sum(row['success_rows'] for row in ranks)>0)
launcher_text=(root/'launcher.log').read_text(errors='replace')
result=dict(passed=passed,reused=False,record=str(record),environment_fingerprint=fingerprint,
            devices=list(range(16)),accelerator='aiv_only',tool_sha256=provenance['tool_sha256'],
            launcher=str(launcher),command=command,exit=exit_code,timed_out=timed_out,cleanup=cleanup,
            ranks=ranks,launcher_errors=[line[-220:] for line in launcher_text.splitlines()
                                        if re.search(r'error|fail|timeout|killed',line,re.I)][-4:])
record.write_text(json.dumps(result,separators=(',',':')))
print(json.dumps(result,separators=(',',':')))
raise SystemExit(0 if passed else 1)
'''


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--args-file',type=Path,required=True)
    args=json.loads(cli.parse_args().args_file.read_text())
    assert args['devices']==list(range(16))
    phase=args.get('phase','run')
    assert phase in ('run','status')
    helpers=(HERE/'run_remote.py').read_text().split('\nroot = Path(sys.argv[1])',1)[0]
    shell='set -e; source '+shlex.quote(TOOLKIT)+' >/dev/null; exec python3 - 16 '+shlex.quote(TOOLKIT)+' '+phase
    result=ssh(['bash','-lc',shell], 'qualification-aiv-once.log',timeout=380,data=(helpers+REMOTE).encode())
    if result.returncode:
        Path('qualification-aiv-once-failed-output.log').write_bytes(result.stdout+result.stderr)
        return 1
    report=json.loads(result.stdout)
    if phase=='run':
        assert report['passed'] and report['devices']==list(range(16)) and report['accelerator']=='aiv_only'
    print(json.dumps(report,separators=(',',':')))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
