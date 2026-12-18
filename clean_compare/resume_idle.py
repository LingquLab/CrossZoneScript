"""Continue after an idle-only timeout, verifying no prior NPU launch before resuming."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

CHECK=r'''
import json,pathlib
base=pathlib.Path('/tmp/small-bs-clean-e5b6781b-run')
p=base/'small-bs-clean-e5b6781b-20261218-a1.json';report=json.loads(p.read_text())
assert report['state']=='WAITING_IDLE_WINDOW_ENDED' and report['started_npu'] is False
assert not report.get('workers') and not report.get('results') and not report.get('lock_acquisition')
print(json.dumps(dict(state=report['state'],started_npu=False,workers=[],results=[],locks_acquired=False)))
'''


def build(here):
    path=here/'run.py';assert hashlib.sha256(path.read_bytes()).hexdigest()=='8bd9416a6cd8ceded9b22ad95d2db0d9aa493511d85c28c90ef9301fcb065c18'
    source=path.read_text()
    old="output=root/'small-bs-clean-20261218-full.json';assert not output.exists(),'READ_PRIOR_STATE_BEFORE_RESUMING'"
    assert source.count(old)==1;source=source.replace(old,"output=root/'small-bs-clean-20261218-full.json';assert output.exists()")
    old="report=dict(main=MAIN,revision=REV,results=[],completed_keys=[],attempts=[],failed_jobs=[],all_finished_owned_remaining_zero=True)"
    assert source.count(old)==1;source=source.replace(old,"report=json.loads(output.read_text())")
    source=source.replace("queue=batches();deadline=", "queue=batches(report['completed_keys']);deadline=")
    source=source.replace("audit=root/'small-bs-clean-20261218-audit'", "audit=root/'small-bs-clean-20261218-resume1-audit'")
    source=source.replace("run_id='small-bs-clean-e5b6781b-20261218-a'", "run_id='small-bs-clean-e5b6781b-20261218-resume1-a'")
    source=source.replace('PORT_BASE=63000','PORT_BASE=63200')
    compile(source,'resume-idle-runner','exec');return source


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args_path=parser.parse_args().args_file
    args=json.loads(Path(args_path).read_text());root=Path.cwd();here=Path(__file__).resolve().parent
    sys.path.insert(0,str(here.parent/'mega_env'));sys.path.insert(0,str(here));import run
    prior=root/'runs/small-bs-clean-run/1/execution'
    assert json.loads((prior/'script-source.json').read_text())['commit']=='4f4c0852e3e0af8f6c3d5586d05780fa072b2f23'
    status=json.loads((prior/'execution.json').read_text());assert status['status']=='EXITED' and status['exit_code']==1
    previous=json.loads((root/'small-bs-clean-20261218-full.json').read_text())
    assert previous['state']=='WAITING_IDLE_WINDOW_ENDED' and previous['all_finished_owned_remaining_zero']
    assert not previous['results'] and not previous['completed_keys'] and not previous['failed_jobs']
    archive=root/'small-bs-clean-20261218-before-resume1.json';assert not archive.exists(),'RESUME_ALREADY_ATTEMPTED_READ_STATE'
    verified=run.invoke(args,CHECK,40);assert verified['started_npu'] is False and verified['locks_acquired'] is False
    archive.write_text(json.dumps(previous))
    sys.argv=[str(here/'run.py'),'--args-file',args_path]
    exec(compile(build(here),'resume-idle-runner','exec'),dict(__name__='__main__',__file__=str(here/'run.py')))


if __name__=='__main__':main()
