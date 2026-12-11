"""Read the PCI topology of one explicitly requested host and retain raw SSH evidence."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host=args['host'];assert host in ('root@90.90.93.79','root@90.90.93.84','root@90.90.93.184')
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,'python3','-'],
                     input=Path(__file__).with_name('pci_topology_remote.py').read_bytes(),capture_output=True,timeout=65)
    log=Path('ep16-pci-topology-'+host.rsplit('.',1)[1]+'.green.log');log.write_bytes(r.stdout+r.stderr)
    assert r.returncode==0,'read-only PCI topology query failed; see '+str(log)
    row=json.loads(r.stdout);row['host']=host
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<18000
    print(output)


if __name__=='__main__':main()
