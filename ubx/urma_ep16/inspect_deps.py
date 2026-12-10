import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''import json,pathlib,sys
roots=[]
matches=[]
for p in sorted(pathlib.Path('/root').glob('**/.ubx-clock-revision')):
    matches.append(str(p))
for p in sorted(pathlib.Path('/root').glob('*')):
    if not p.is_dir(): continue
    rows={'path':str(p),'exists':p.is_dir()}
    rows['clock_revision']=(p/'clock-source/.ubx-clock-revision').is_file()
    rows['straggler']=(p/'clock-install/include/tilexr_straggler.h').is_file()
    roots.append(rows)
print(json.dumps({'roots':roots,'revision_files':matches[:32]},separators=(',',':')))
'''

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'));host=args.get('host','root@90.90.93.184')
    assert host=='root@90.90.93.184'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=45)
    Path('urma-ep16-deps-184.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode: raise RuntimeError('dependency inspection failed; evidence retained in urma-ep16-deps-184.green.log')
    print(result.stdout.decode().strip())
if __name__=='__main__':main()
