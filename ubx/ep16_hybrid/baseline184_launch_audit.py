"""Build the diagnostic Host on .184, run only BS512, and correlate saved task IDs with plog."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

REVISION='f74342cefbf62a21b4585dac83630189da4028d6'
ROOT='/root/ubx-ep16-task-audit-'+REVISION[:12]
HOST='root@90.90.93.184'
OPTIONS=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file.resolve();args=json.loads(path.read_text(encoding='utf-8'))
    assert args['host']==HOST and args['bs']==512
    assert args['revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
    assert args['task_audit_revision']==REVISION
    assert args['audit_attempt']==6 and args['query_qp_attributes'] is True
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    log=Path('ep16-baseline184-task-audit-prepare.green.log')
    def call(command,payload=None,timeout=180):
        result=subprocess.run(command,input=payload,capture_output=True,timeout=timeout)
        with log.open('ab') as output:output.write(result.stdout+result.stderr)
        assert result.returncode==0,'audit preparation failed; saved '+str(log)+'; '+result.stderr.decode(errors='replace')[-1200:]
        return result.stdout
    def remote(command,payload=None,timeout=180):return call([ssh,*OPTIONS,HOST,shlex.join(command)],payload,timeout)
    remote(['python3','-c','import pathlib,sys;assert not pathlib.Path(sys.argv[1]).exists(),"audit directory already exists; inspect saved effects"',ROOT])
    with tempfile.TemporaryDirectory(prefix='ep16-task-audit-',dir=Path.cwd(),ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve();repo=work/'candidate';archive=work/'source.tar.gz'
        call(['git','init','--quiet',str(repo)])
        call(['git','-c','http.version=HTTP/1.1','-c','http.https://github.com/.sslVerify=false','-C',str(repo),
              'fetch','--no-tags','--depth=1','https://github.com/LingquLab/TileXR.git',REVISION],timeout=240)
        assert call(['git','-C',str(repo),'rev-parse','FETCH_HEAD']).decode().strip()==REVISION
        call(['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),REVISION,'dispatch/dispatch-release'])
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        remote(['mkdir',ROOT]);call([scp,*OPTIONS,str(archive),HOST+':'+ROOT+'/source.tar.gz'],timeout=240)
        setup='set -e\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\nexec '+shlex.join(['python3','-',digest])+'\n'
        remote(['bash','-lc',setup],Path(__file__).with_name('baseline184_launch_audit_build.py').read_bytes(),timeout=900)
    run=subprocess.run([sys.executable,str(Path(__file__).with_name('baseline512.py')),'--args-file',str(path)],
                       capture_output=True,timeout=720)
    Path('ep16-baseline184-task-audit-run.green.log').write_bytes(run.stdout+run.stderr)
    # A reproduced baseline failure remains a failure; successful evidence collection is reported separately.
    collected=remote(['python3','-','6'],Path(__file__).with_name('baseline184_launch_audit_results.py').read_bytes(),timeout=90)
    row=json.loads(collected);row['baseline_runner_exit_code']=run.returncode
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
