"""Read bounded task logs and current NIC state; never launch workers or clean devices."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,pathlib,re
cases=[('bd58a4407189',3),('8ea0eaee462f',1)]
result=[]
for revision,attempt in cases:
 root=pathlib.Path('/root/ubx-ep16-urma-'+revision)
 case=root/('bs512-full-nda32p5-urma-'+str(attempt))
 rows=[]
 for rank in (0,2,6,14):
  path=case/('rank'+str(rank))/'worker.log'
  if not path.is_file():continue
  assert path.stat().st_size<8*1024*1024
  lines=path.read_text(errors='replace').splitlines()
  selected=[line for line in lines if re.search(r'UDMA|NDA|RDMA|queue|register|ERROR|error|failed|mismatch|invalid',line)]
  def clean(line):
   line=re.sub(r'[\x00-\x1f\x7f]',' ',line).replace(str(root),'<run>')
   return line[:280]
  rows.append({'rank':rank,'log_bytes':path.stat().st_size,'mtime':path.stat().st_mtime,
    'selected_count':len(selected),'first':list(map(clean,selected[:8])),
    'last':list(map(clean,selected[-3:]))})
 result.append({'revision':revision,'attempt':attempt,'ranks':rows})
nics=[]
for index in range(8):
 base=pathlib.Path('/sys/class/infiniband')/('hrn5_'+str(index))
 ports=[]
 for port in sorted((base/'ports').glob('*')):
  item={'port':port.name}
  for name in ('state','phys_state','link_layer','rate'):
   file=port/name
   if file.is_file():item[name]=file.read_text().strip()[:100]
  counters={}
  for name in ('port_xmit_discards','port_rcv_errors','link_downed','symbol_error','port_rcv_remote_physical_errors'):
   file=port/'counters'/name
   if file.is_file():counters[name]=file.read_text().strip()[:40]
  item['counters_since_boot']=counters;ports.append(item)
 nics.append({'nic':base.name,'present':base.exists(),'ports':ports})
print(json.dumps({'saved_cases':result,'nic_state_now':nics},separators=(',',':')))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 parser.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 command=[ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
          'root@90.90.93.188',shlex.join(['python3','-'])]
 result=subprocess.run(command,input=REMOTE.encode(),capture_output=True,timeout=45)
 Path('urma-ep16-transport-evidence.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'saved transport evidence read failed'
 row=json.loads(result.stdout)
 print(json.dumps(row,separators=(',',':')))

if __name__=='__main__':main()
