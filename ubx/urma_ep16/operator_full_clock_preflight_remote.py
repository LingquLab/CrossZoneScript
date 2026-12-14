"""Read server79's fixed clock dependencies, input paths and occupancy; no launches."""
from concurrent.futures import ThreadPoolExecutor
import hashlib,json,pathlib,re,socket,subprocess

assert socket.gethostname()=='root-79','wrong target host'
base=pathlib.Path('/root')
clock=base/'ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'
marker=clock/'clock-source/.ubx-clock-revision'
clock_revision=marker.read_text().strip() if marker.is_file() else None
clock_git=clock/'clock-source/.git'
if clock_revision is None and clock_git.exists():
 result=subprocess.run(['git','-C',str(clock/'clock-source'),'rev-parse','HEAD'],capture_output=True,text=True,timeout=10)
 if result.returncode==0:clock_revision=result.stdout.strip()
paths={'cann_env':'/usr/local/Ascend/cann-9.3.0/set_env.sh',
 'rootinfo':'/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json',
 'clock_source':str(clock/'clock-source'),'clock_install':str(clock/'clock-install')}
fixtures=[]
for folder in sorted(base.glob('ubx-*')):
 if not folder.is_dir():continue
 for suffix in ('fixtures/ep16/bs512/expert_ids.bin','fixtures/bs512/expert_ids.bin','fixture/ep16/bs512/expert_ids.bin','fixtures/expert_ids.bin'):
  p=folder/suffix
  if p.is_file() and p.stat().st_size==16*512*8*4:
   fixtures.append({'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
   if len(fixtures)>=12:break
 if len(fixtures)>=12:break
builds=[]
for prefix in ('8e2afd705c51','bac66bbde93c','73eef8d9733e'):
 p=base/('ubx-ep16-urma-'+prefix)
 builds.append({'root':str(p),'exists':p.is_dir(),
  'build_status':(p/'build-status.txt').read_text().strip() if (p/'build-status.txt').is_file() else None})
def probe(device):
 r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
 pids=sorted({int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',r.stdout,re.I)})
 known=r.returncode==0 and bool(re.search(rf'NPU ID\s*:\s*{device}\b',r.stdout))
 return {'device':device,'state':('busy' if pids else 'idle') if known else 'unknown','pids':pids}
with ThreadPoolExecutor(max_workers=4) as pool:occupancy=list(pool.map(probe,range(16)))
nics=[]
for p in sorted(pathlib.Path('/sys/class/infiniband').glob('hrn5_*')):
 state=p/'ports/1/state';rate=p/'ports/1/rate'
 nics.append({'name':p.name,'state':state.read_text().strip() if state.is_file() else None,
              'rate':rate.read_text().strip() if rate.is_file() else None})
print(json.dumps({'host':'root@90.90.93.79','read_only':True,'paths':paths,
 'path_exists':{k:pathlib.Path(v).exists() for k,v in paths.items()},'clock_revision':clock_revision,
 'clock_header':(clock/'clock-install/include/tilexr_straggler.h').is_file(),
 'clock_libraries':[str(p) for p in sorted((clock/'clock-install').glob('lib*/libtilexr-diagnostics.so*'))][:4],
 'fixtures':fixtures,'builds':builds,'occupancy':occupancy,'nics':nics},separators=(',',':')))
