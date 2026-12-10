"""Compare current NIC identities with retained successful EP16 logs, without changing the host."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,pathlib,re,socket,subprocess,sys
host=sys.argv[1];rows=[]
def text(path):
 try:return path.read_text(errors='replace').strip()
 except OSError:return None
for nic in sorted(pathlib.Path('/sys/class/infiniband').iterdir()):
 device=(nic/'device').resolve();driver=device/'driver'
 rows.append(dict(name=nic.name,pci=device.name,driver=driver.resolve().name if driver.exists() else None,
  vendor=text(device/'vendor'),device=text(device/'device'),state=text(nic/'ports/1/state'),
  link=text(nic/'ports/1/phys_state'),rate=text(nic/'ports/1/rate')))
assert len(rows)<=16
verbs=None
if rows:
 try:
  result=subprocess.run(['ibv_devinfo','-d',rows[0]['name']],capture_output=True,text=True,timeout=15)
  fields=[line.strip() for line in result.stdout.splitlines() if re.match(r'\s*(hca_id|fw_ver|vendor_id|vendor_part_id|hw_ver|active_mtu|state|phys_port_cnt|transport):',line)]
  verbs=dict(exit_code=result.returncode,fields=fields[:12],error=result.stderr.strip()[:160])
 except (OSError,subprocess.TimeoutExpired) as error:verbs=dict(error=type(error).__name__)
version=pathlib.Path('/usr/local/Ascend/driver/version.info')
driver=[line.strip() for line in (text(version) or '').splitlines() if re.match(r'(Version|ascendhal_version|Innerversion|compatible_version)=',line)]
roots={'84':['7e8aba1a34ae','7ed30e6f4e28'], '184':[], '188':['bd58a4407189','9cc750a67a64']}
history=[]
for prefix in roots[host.rsplit('.',1)[1]]:
 root=pathlib.Path('/root/ubx-ep16-urma-'+prefix);case=root/'bs512-full-nda32p5-urma-2'
 summary=case/'summary.json';log=case/'rank0/worker.log'
 if not summary.is_file() or summary.stat().st_size>65536:continue
 data=json.loads(summary.read_bytes());assert data.get('passed') is True
 lines=(text(log) or '').splitlines()
 selected=[line.strip() for line in lines if re.search(r'RDMA selected |RDMA AIV |driver version|firmware|CANN environment',line,re.I)]
 history.append(dict(revision=prefix,passed=True,case=str(case),nic_evidence=selected[:4]))
env=[]
for name in ('cann-9.2.T101','cann-9.2.T102','cann-9.3.0','cann','ascend-toolkit'):
 p=pathlib.Path('/usr/local/Ascend')/name
 if (p/'set_env.sh').is_file():env.append(dict(path=str(p),resolved=str(p.resolve())))
print(json.dumps(dict(hostname=socket.gethostname(),nics=rows,verbs=verbs,driver_version=driver,
 cann_env=env,successful_history=history,note='Names and present identities are observed; historical PCI/driver identity is unavailable unless explicitly logged.'),separators=(',',':')))
'''

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'));host=args['host']
    assert host in ('root@90.90.93.84','root@90.90.93.184','root@90.90.93.188')
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
        shlex.join(['python3','-',host])],input=REMOTE.encode(),capture_output=True,timeout=75)
    Path('ep16-nic-environment-'+host.rsplit('.',1)[1]+'.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'NIC environment query failed; see saved green log'
    row=json.loads(result.stdout);row['host']=host
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<6500
    print(output)

if __name__=='__main__':main()
