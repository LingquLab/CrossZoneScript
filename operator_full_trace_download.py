"""Download one retained full-operator trace to an exclusive green-local directory; no checksum."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    host,revision,trial=args['host'],args['revision'],args['trial']
    assert host in ('root@90.90.93.184','root@90.90.93.79','root@90.90.93.188')
    assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('trial[0-9]+',trial)
    directory=Path(args['directory']);directory.mkdir(parents=True,exist_ok=False)
    windows=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/scp.exe'
    scp=str(windows) if windows.exists() else shutil.which('scp')
    bs=args.get('bs',512);assert bs in (32,64,128,256,512)
    source=f'{host}:/root/ubx-ep16-urma-{revision[:12]}/operator-full-{trial}/groups4-bs{bs}/rank*.jsonl.trace.jsonl'
    result=subprocess.run([scp,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
        '-X','buffer=16384','-X','nrequests=1',source,str(directory.resolve())],capture_output=True,timeout=300)
    Path('operator-full-trace-download.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'trace download failed; transfer log retained'
    if args.get('clock_aligned',False):
        models=source.replace('rank*.jsonl.trace.jsonl','rank*.jsonl.clock.json')
        result=subprocess.run([scp,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
            '-X','buffer=16384','-X','nrequests=1',models,str(directory.resolve())],capture_output=True,timeout=120)
        Path('operator-full-clock-download.green.log').write_bytes(result.stdout+result.stderr)
        assert result.returncode==0,'clock metadata download failed; transfer log retained'
    print(json.dumps({'downloaded':True,'destination':str(directory.resolve()),'verification':'not requested'}))


if __name__=='__main__':
    main()
