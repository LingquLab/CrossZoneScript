"""Inspect retained EP16 components and passing receipts on the requested host; never build or launch."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,pathlib,re,sys
revision=sys.argv[1];root=pathlib.Path('/root/ubx-ep16-urma-'+revision[:12])
def small(path):
 return path.read_text().strip() if path.is_file() and path.stat().st_size<1024 else None
files=['build-revision','build-status.txt','build-tail-diagnostics',
 'dispatch-build/ubx_dispatch_hardware_ep16','dispatch-build/ubx_dispatch_ep16.o',
 'dispatch-build/ubx_dispatch_ep16_profile.o','dispatch-build/ubx_round_barrier_ep16.o',
 'dispatch-build/ubx_clock_calibrate','dispatch-build/ubx_clock_wait.o',
 'source/dispatch/dispatch-release/tests/hardware/run_dispatch_ep16.py',
 'fixtures/ep16/bs512/expert_ids.bin']
artifacts=[{'name':name,'exists':(root/name).is_file(),'bytes':(root/name).stat().st_size if (root/name).is_file() else None} for name in files]
passes=[]
for candidate in sorted(pathlib.Path('/root').glob('ubx-ep16-urma-*')):
 if not candidate.is_dir():continue
 for summary in sorted(candidate.glob('bs512-full-nda32p5-urma-*/summary.json')):
  if not summary.is_file() or summary.stat().st_size>65536:continue
  row=json.loads(summary.read_bytes())
  if not row.get('passed'):continue
  passes.append(dict(root=str(candidate),case=summary.parent.name,revision=small(candidate/'build-revision'),
   bs=row.get('bs'),percent=row.get('rdma_two_hop_percent'),warmup=row.get('warmup'),measured=row.get('measured'),
   rank_mean_us=row.get('rank_mean_us')))
assert len(passes)<=64
names=['/usr/local/Ascend/cann-9.2.T101/set_env.sh','/usr/local/Ascend/cann/set_env.sh','/usr/local/Ascend/ascend-toolkit/set_env.sh']
libraries=[str(p.relative_to(root)) for folder in ('runtime-install/lib','runtime-install/lib64','dispatch-build')
 for p in sorted((root/folder).glob('libtile-comm.so*')) if p.is_file()]
build_kernel=[p.name for p in sorted((root/'dispatch-build').glob('*.o'))][:16]
topology=pathlib.Path('/root/ubx-urma-bandwidth-397a33d9c9fe/same_zone_across_4p-rootinfo.json')
clock=pathlib.Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install')
existing=[p.name for p in sorted(root.glob('bs512-full-nda32p5-urma-*')) if p.is_dir()]
print(json.dumps(dict(root=str(root),exists=root.is_dir(),revision=small(root/'build-revision'),build=small(root/'build-status.txt'),
 diagnostic_mode=small(root/'build-tail-diagnostics'),artifacts=artifacts,libraries=libraries,kernel_objects=build_kernel,
 prior_passes=passes,existing_cases=existing,cann_env=[p for p in names if pathlib.Path(p).is_file()],
 nics=sorted(p.name for p in pathlib.Path('/sys/class/infiniband').iterdir()),topology_exists=topology.is_file(),
 clock_install_exists=clock.is_dir()),separators=(',',':')))
'''

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    host=args['host'];assert host=='root@90.90.93.188'
    revision=args['revision'];assert re.fullmatch('[a-f0-9]{40}',revision)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
        shlex.join(['python3','-',revision])],input=REMOTE.encode(),capture_output=True,timeout=60)
    Path('ep16-retained-control.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'retained component inspection failed; see saved green log'
    output=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(output.encode())<6500
    print(output)

if __name__=='__main__':main()
