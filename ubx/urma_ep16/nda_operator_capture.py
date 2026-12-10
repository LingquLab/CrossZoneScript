"""Build/run the diagnostic operator and return retained SQ analysis, including failed tests."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file;args=json.loads(path.read_text(encoding='utf-8'))
    revision=args['revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
    assert args.get('sq_diagnostics') is True and args.get('tail_diagnostics') is True and args['host']=='root@90.90.93.79'
    for phase,entry,budget in [('build','stage.py',1900),('test','run.py',900)]:
        result=subprocess.run([sys.executable,str(Path(__file__).with_name(entry)),'--args-file',str(path)],capture_output=True,timeout=budget)
        log=Path('nda-operator-'+phase+'-'+revision[:12]+'.green.log');log.write_bytes(result.stdout+result.stderr)
        if phase=='build' and result.returncode:raise RuntimeError('build failed; evidence '+str(log))
        if phase=='test':test_code=result.returncode
    root='/root/ubx-ep16-urma-'+revision[:12]
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
    command=['python3','-',root,revision,str(args.get('attempt',1))]
    analysis=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',args['host'],shlex.join(command)],
                            input=Path(__file__).with_name('nda_operator_analysis_remote.py').read_bytes(),capture_output=True,timeout=90)
    Path('nda-operator-analysis-'+revision[:12]+'.green.log').write_bytes(analysis.stdout+analysis.stderr)
    if analysis.returncode:raise RuntimeError('operator evidence analysis failed')
    row=json.loads(analysis.stdout);row['test_exit_code']=test_code
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
