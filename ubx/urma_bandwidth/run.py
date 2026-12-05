"""Upload and invoke the bounded test script on server 188."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_bytes())
    mode=args['mode']
    attempt=int(args.get('attempt',1))
    assert mode in ('within_4p','same_zone_across_4p') and attempt>0
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.is_file() else shutil.which('ssh')
    root='/root/ubx-urma-bandwidth-554a61b9e420'
    deps='/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'
    script=Path(__file__).with_name('remote_run.py').read_bytes().replace(b'\r\n',b'\n')
    command=('source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null && '
             'export LD_LIBRARY_PATH='+root+'/urma-install/lib:'+root+'/urma-install/lib64:'+root+'/dispatch-build:$LD_LIBRARY_PATH && '
             'python3 - '+mode+' '+str(attempt))
    import shlex
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.188',shlex.join(['bash','-lc',command])],input=script,capture_output=True,timeout=650)
    Path('urma188-run-'+mode+'-'+str(attempt)+'.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0, 'URMA case failed, inspect local run log'
    print(json.dumps(json.loads(result.stdout)))

if __name__=='__main__': main()
