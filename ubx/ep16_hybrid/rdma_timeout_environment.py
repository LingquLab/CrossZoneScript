"""Compare read-only RDMA timeout-related driver parameters on explicitly named hosts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'));hosts=args['hosts']
    assert 1<=len(hosts)<=3 and len(set(hosts))==len(hosts)
    assert set(hosts)<=set(('root@90.90.93.84','root@90.90.93.184','root@90.90.93.188'))
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    payload=Path(__file__).with_name('rdma_timeout_environment_remote.py').read_bytes()
    def query(host):
        result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                               host,shlex.join(['python3','-'])],input=payload,capture_output=True,timeout=100)
        Path('ep16-timeout-environment-'+host.rsplit('.',1)[1]+'.green.log').write_bytes(result.stdout+result.stderr)
        assert result.returncode==0,host+' metadata query failed; '+result.stderr.decode(errors='replace')[-900:]
        row=json.loads(result.stdout);row['host']=host;return row
    with ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(query,hosts))
    print(json.dumps({'read_only':True,'npu_work_launched':False,'hosts':rows},separators=(',',':')))


if __name__=='__main__':main()
