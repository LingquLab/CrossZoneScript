"""Build a pinned observer, run original kernels, then retain original failure and late evidence."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file.resolve();args=json.loads(path.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188' and args['nda_late_observe'] is True
    assert args['tail_diagnostics'] is True and float(args['percent'])==32.5
    result=None
    for phase,entry,timeout in [('build','stage.py',1900),('test','run.py',900)]:
        result=subprocess.run([sys.executable,str(Path(__file__).with_name(entry)),'--args-file',str(path)],capture_output=True,timeout=timeout)
        log=Path('ep16-full-late-'+args['revision'][:12]+'-'+phase+'.green.log');log.write_bytes(result.stdout+result.stderr)
        if phase=='build':assert result.returncode==0,'build failed; evidence retained in '+str(log)
    test_exit=result.returncode
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    root='/root/ubx-ep16-urma-'+args['revision'][:12]
    command=['python3','-',root,args['revision'],str(args['attempt'])]
    source=Path(__file__).with_name('full_late_summary_remote.py').read_bytes()
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',args['host'],shlex.join(command)],input=source,capture_output=True,timeout=60)
    log=Path('ep16-full-late-summary.green.log');log.write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'late evidence collection failed; evidence retained in '+str(log)
    row=json.loads(result.stdout);assert row['collection_complete'] and row['revision']==args['revision']
    row['original_test_exit_code']=test_exit
    row['original_test_passed']=test_exit==0
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
