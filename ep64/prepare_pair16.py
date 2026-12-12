"""Select two idle nodes, inspect only their existing deepep_test runtime, and query candidate Git access."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import wait_idle16
from check_environment import CONTAINER_ENV, HOST_CODE, call

def main():
    wait_idle16.main()
    state=json.loads(Path('idle16-evidence.json').read_text())
    selected=state['selected']
    report={'ranks':16,'selected':selected,'occupancy':state,'npu_workload_started':False}
    if selected:
        environment=[]
        for alias in selected:
            environment.append({'alias':alias,'network':call(alias,'python3 -c '+shlex.quote(HOST_CODE),20),
                                'container':call(alias,'docker exec deepep_test python3 -c '+shlex.quote(CONTAINER_ENV),75)})
        report['environment']=environment
    git=shutil.which('git')
    report['git_access']={'available':bool(git)}
    if git:
        env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
        try:
            p=subprocess.run([git,'-c','credential.interactive=never','ls-remote','https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git','refs/heads/codex/urma-dispatch-data-as-flag-ep16'],capture_output=True,text=True,timeout=35,env=env)
            report['git_access'].update(exit=p.returncode,revision=p.stdout.split()[0] if p.returncode==0 and p.stdout.split() else None)
        except subprocess.TimeoutExpired:report['git_access']['state']='timeout'
    Path('pair16-evidence.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
if __name__=='__main__':main()
