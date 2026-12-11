"""Read the failed stage logs and existing candidate metadata; do not build or launch NPU work."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

REMOTE='''import json,pathlib,socket
assert socket.gethostname()=='root-79'
root=pathlib.Path('/root/ubx-ep16-urma-904079d14f44')
result={'read_only':True,'npu_work_launched':False,'root_exists':root.is_dir(),
        'bs32_case_exists':(root/'bs32-full-nda0-urma-1').exists(),'metadata':{}}
for name in ('build-revision','build-status.txt','build-mode','build-tail-diagnostics','build-sq-diagnostics'):
 p=root/name
 result['metadata'][name]=p.read_text().strip() if p.is_file() and p.stat().st_size<512 else None
result['executables']={name:(root/'dispatch-build'/name).is_file() for name in ('ubx_dispatch_hardware_ep16','ubx_dispatch_ep16.o','ubx_clock_calibrate','ubx_clock_wait.o')}
print(json.dumps(result,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={'host':'root@90.90.93.79'}
    cwd=Path.cwd().resolve();session='85a94db2-3a94-40ae-9a34-715a35632a19'
    roots=[p for p in (cwd,*cwd.parents) if p.name==session and (p/'runs').is_dir()];assert len(roots)==1
    name='ep16-bs32-3sge79-stage.green.log'
    paths=[roots[0]/'runs/ep16-urma3sge-bs32-server79-build-run/1/execution'/name,roots[0]/name]
    found=[p for p in paths if p.is_file()];assert found,'saved stage log missing'
    path=found[0];assert path.stat().st_size<128000
    lines=path.read_text(errors='replace').splitlines()
    errors=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[-350:] for line in lines if line.startswith(('AssertionError:','RuntimeError:','OSError:','PermissionError:','FileNotFoundError:'))]
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    run=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
        'root@90.90.93.79',shlex.join(['python3','-I','-'])],input=REMOTE.encode(),capture_output=True,timeout=40)
    Path('ep16-bs32-3sge79-build-recovery.green.log').write_bytes(run.stdout+run.stderr)
    assert run.returncode==0,'read-only metadata recovery failed; inspect saved log'
    row=json.loads(run.stdout);row['saved_stage_errors']=errors[-4:]
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<6000
    print(output)


if __name__=='__main__':main()
