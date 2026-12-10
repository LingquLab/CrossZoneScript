"""Remove only an incomplete EP16 candidate build directory on the requested host."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];host=args.get('host','root@90.90.93.184')
    assert len(revision)==40 and all(c in '0123456789abcdef' for c in revision)
    assert host=='root@90.90.93.184'
    root='/root/ubx-ep16-urma-'+revision[:12]
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    remote="import pathlib,shutil,sys; p=pathlib.Path(sys.argv[1]); s=p/'build-status.txt'; status=s.read_text().strip() if s.exists() else None; assert status != 'complete 0', status; shutil.rmtree(p); print('removed',p)"
    remote_command=shlex.join(['python3','-c',remote,root])
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,remote_command],capture_output=True,timeout=45)
    Path('urma-ep16-cleanup-184.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode: raise RuntimeError('cleanup failed; evidence retained in urma-ep16-cleanup-184.green.log')
    print(json.dumps({'host':host,'removed':root},separators=(',',':')))

if __name__=='__main__':main()
