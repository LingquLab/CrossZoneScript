"""Inspect an authorized EP16 target's retained prerequisites and device mapping, without launches."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host=args['host'];assert host in ('root@90.90.93.79','root@90.90.93.84','root@90.90.93.184','root@90.90.93.188')
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    script=Path(__file__).with_name('host_ready_remote.py').read_bytes()
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
        shlex.join(['python3','-'])],input=script,capture_output=True,timeout=150)
    Path('ep16-host-ready-'+host.rsplit('.',1)[1]+'.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:
        print(json.dumps({'host':host,'inspection_succeeded':False,'remote_exit':result.returncode,
                          'diagnostic':result.stderr.decode(errors='replace')[-1400:]}));return
    row=json.loads(result.stdout);row['host']=host
    text=json.dumps(row,separators=(',',':'));assert len(text.encode())<6500
    print(text)


if __name__=='__main__':main()
