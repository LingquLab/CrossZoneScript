"""Copy task-owned artifacts inside green, verify hashes and smoke on host79."""
import hashlib,json,shlex,subprocess
from pathlib import Path
from transport import find_ssh
root='/root/ubx-sixpeer-e5c3f2fc'
source=find_ssh('90.90.93.188');target=find_ssh('90.90.93.79')
items=['source-03592af','source-a1ae3eb']
for short,peers in [('03592af',3),('03592af',12),('a1ae3eb',9)]:
 items.append(f'build-{short}-p{peers}.receipt.json')
 items += [f'build-{short}-p{peers}/'+name for name in ['ubx_ep16_first_hop','ubx_ep16_first_hop.o','ubx_clock_calibrate','ubx_clock_wait.o']]
archive=Path('peer-artifacts79.tar.gz')
with archive.open('xb') as f:
 p=subprocess.run([*source,shlex.join(['tar','-czf','-','-C',root,*items])],stdout=f,stderr=subprocess.PIPE,timeout=180)
assert p.returncode==0,'Artifact packing failed'
check="import pathlib; r=pathlib.Path("+repr(root)+"); assert all(not (r/n).exists() for n in ['source-03592af','source-a1ae3eb','build-03592af-p3','build-03592af-p12','build-a1ae3eb-p9'])"
p=subprocess.run([*target,'python3 -'],input=check,text=True,capture_output=True,timeout=30)
assert p.returncode==0,'Destination exists; inspect previous effects before copying'
with archive.open('rb') as f:
 p=subprocess.run([*target,'tar -xzf - -C '+root],stdin=f,capture_output=True,timeout=180)
assert p.returncode==0,'Artifact unpack failed; inspect before replay'
scripts=root+'/scripts-modes79-smoke'
p=subprocess.run([*target,'mkdir '+scripts],capture_output=True,timeout=20);assert p.returncode==0
for name in ['health.py','remote_modes79_smoke.py']:
 p=subprocess.run([*target,'cat > '+scripts+'/'+name],input=Path(__file__).with_name(name).read_text(),text=True,capture_output=True,timeout=30);assert p.returncode==0
p=subprocess.run([*target,'python3 '+scripts+'/remote_modes79_smoke.py'],text=True,capture_output=True,timeout=3500)
Path('modes79-smoke.stdout').write_text(p.stdout);Path('modes79-smoke.stderr').write_text(p.stderr)
assert p.returncode==0,'Host79 smoke failed; inspect saved evidence without replay'
result=json.loads(p.stdout);result['transfer_archive_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
print(json.dumps(result))
