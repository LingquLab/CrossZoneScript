"""Read bounded EP16 host, NIC, CANN, retained clock and qualification metadata; never mutate devices."""
import concurrent.futures,json,pathlib,re,subprocess


def small(path,limit=4096):
    return path.read_text(errors='replace').strip() if path.is_file() and path.stat().st_size<=limit else None


def read(path):
    try:return path.read_text().strip()
    except OSError:return None


def occupancy(device):
    try:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    except (OSError,subprocess.TimeoutExpired) as e:return dict(device=device,state='unknown',error=type(e).__name__)
    pids=sorted({int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)})
    recognized=bool(re.search(rf'NPU ID\s*:\s*{device}\b',p.stdout)) and bool(pids or 'No process in device' in p.stdout)
    return dict(device=device,state=('busy' if pids else 'idle') if p.returncode==0 and recognized else 'unknown',pids=pids)


root=pathlib.Path('/root');folders=sorted(p for p in root.glob('ubx-*') if p.is_dir());assert len(folders)<300
clocks=[];topologies=[];prior=[]
for folder in folders:
    for name in ('clock-source','clock','TileXR'):
        revision=small(folder/name/'.ubx-clock-revision',128)
        if revision:clocks.append(dict(root=str(folder),source=name,revision=revision,
            header=(folder/'clock-install/include/tilexr_straggler.h').is_file(),
            calibrator=(folder/'dispatch-build/ubx_clock_calibrate').is_file() or (folder/'build/ubx_clock_calibrate').is_file()))
    for path in folder.glob('*rootinfo.json'):
        if path.is_file() and path.stat().st_size<65536:topologies.append(dict(path=str(path),bytes=path.stat().st_size))
    for path in folder.glob('bs512-full-nda32p5-urma-*/summary.json'):
        if path.stat().st_size>65536:continue
        row=json.loads(path.read_bytes())
        if row.get('passed'):prior.append(dict(root=str(folder),case=path.parent.name,revision=small(folder/'build-revision',128)))
qualifications=[]
for path in (root/'ubx-hccl-qualification').glob('*/record.json'):
    if path.is_file() and path.stat().st_size<65536:qualifications.append(dict(path=str(path),bytes=path.stat().st_size))
nics=[]
for nic in sorted(pathlib.Path('/sys/class/infiniband').glob('*')):
    device=(nic/'device').resolve();port=nic/'ports/1'
    nics.append(dict(name=nic.name,pci=device.name,vendor=read(device/'vendor'),device=read(device/'device'),
        driver=(device/'driver').resolve().name,state=read(port/'state'),rate=read(port/'rate')))
info=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30)
assert info.returncode==0
mapping=[];current=None
for line in info.stdout.splitlines():
    match=re.search(r'^\|\s*(\d+)\s+Ascend',line)
    if match:current=int(match.group(1))
    pci=re.search(r'\b([0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7])\b',line)
    if pci and current is not None:mapping.append(dict(device=current,pci=pci.group(1)));current=None
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:devices=list(pool.map(occupancy,range(16)))
canndir=pathlib.Path('/usr/local/Ascend')
cann=[str(p) for p in sorted(canndir.glob('*/set_env.sh')) if p.is_file()]
latest=canndir/'ascend-toolkit/latest/set_env.sh'
if latest.is_file():cann.append(str(latest))
version=small(canndir/'driver/version.info')
print(json.dumps(dict(hostname=subprocess.check_output(['hostname'],text=True).strip(),nics=nics,device_pci=mapping,
    occupancy=devices,clock_roots=clocks[:12],topologies=topologies[:12],qualifications=qualifications[:12],
    prior_passes=prior[:8],cann_env=cann,driver_version=[s for s in (version or '').splitlines() if s.startswith(('Version=','ascendhal_version='))]),separators=(',',':')))
