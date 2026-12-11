"""Run a bounded independent NDA length/SQ probe; keep raw evidence on the target."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
    host=args['host'];assert host in ('root@90.90.93.79','root@90.90.93.188')
    host_tag=host.rsplit('.',1)[1]
    attempt=int(args.get('attempt',1));assert 1<=attempt<=99
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    root='/root/ubx-ep16-urma-'+revision[:12]
    setup='''set -eo pipefail
source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1
'''
    setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64')+':"${LD_LIBRARY_PATH:-}"\n'
    command=['bash','-lc',setup+'exec '+shlex.join(['python3','-',root,revision,str(attempt),json.dumps(args,separators=(',',':'))])]
    analysis_only=args.get('analysis_only',False);assert isinstance(analysis_only,bool)
    source=Path(__file__).with_name('nda_probe_progress_remote.py' if analysis_only else 'nda_probe_remote.py').read_bytes()
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(command)],
                          input=source,capture_output=True,timeout=850)
    log=Path(('ep16-nda-progress-' if analysis_only else 'ep16-nda-length-probe-')+host_tag+'-'+revision[:12]+'-'+str(attempt)+'.green.log')
    log.write_bytes(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('probe collection failed; retained evidence '+str(log))
    output=result.stdout.decode().strip();assert len(output.encode())<11000
    parsed=json.loads(output);assert parsed['collection_complete'] and parsed['revision']==revision
    print(output)


if __name__=='__main__':main()
