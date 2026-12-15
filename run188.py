"""One ABI4 campaign, no reuse of existing trial IDs, bounded public evidence."""
import argparse, contextlib, json, os, runpy, sys, traceback
from pathlib import Path

here=Path(__file__).resolve().parent
host='root@90.90.93.188'
revision='c6a432182e5d4f00a962c6526b69a195c5083182'
probe=r"""
import hashlib,json,pathlib,socket
assert socket.gethostname()=='root-188'
base=pathlib.Path('/root')
clock=base/'ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'
paths={'cann_env':'/usr/local/Ascend/cann-9.2.T101/set_env.sh','rootinfo':'/root/ubx-urma-bandwidth-397a33d9c9fe/same_zone_across_4p-rootinfo.json','clock_source':str(clock/'clock-source'),'clock_install':str(clock/'clock-install')}
assert all(pathlib.Path(p).exists() for p in paths.values())
pci_order=['0000:05:00.0','0000:35:00.0','0000:a5:00.0','0000:d5:00.0','0001:05:00.0','0001:35:00.0','0001:a5:00.0','0001:d5:00.0']
by_pci={(p/'device').resolve().name.lower():p for p in pathlib.Path('/sys/class/infiniband').iterdir()}
for pci in pci_order:
 p=by_pci[pci]
 assert (p/'device/vendor').read_text().strip()=='0x19e5' and (p/'device/device').read_text().strip()=='0x0230'
 assert (p/'ports/1/state').read_text().startswith('4:')
paths['nics']=[by_pci[pci_order[i//2]].name for i in range(16)]
assert (clock/'clock-source/.ubx-clock-revision').read_text().strip()=='3c7195b5fc8bc1584fcb05f891bc32d07e359dff'
for folder in sorted(base.glob('ubx-*')):
 for name in ('fixtures/ep16/bs512/expert_ids.bin','fixtures/bs512/expert_ids.bin','fixture/ep16/bs512/expert_ids.bin','fixtures/expert_ids.bin'):
  p=folder/name
  if p.is_file() and p.stat().st_size==262144 and hashlib.sha256(p.read_bytes()).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f':
   paths['fixture']=str(p);print(json.dumps(paths));raise SystemExit
raise RuntimeError('no matching fixture')
"""
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    a=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert a==dict(revision=revision,host=host,attempt_limit=10,clear_occupants=True,allow_unknown_npu_query=False)
    root=Path('ready-cq-'+revision[:12]+'-server188').resolve()
    root.mkdir();os.chdir(root)
    remote=runpy.run_path(str(here/'operator_full_run.py'))['remote']
    probe_result=remote(host,['python3','-'],probe.encode(),timeout=60)
    Path('probe.log').write_bytes(probe_result.stderr)
    assert probe_result.returncode==0,'preflight dependencies unavailable'
    a.update(json.loads(probe_result.stdout))
    runpy.run_path(str(here/'baseline_source.py'))['stage'](host)
    a.update(source_repository='Choasp/UBX',runtime_revision='67e7f1da3dfcb934fc7ef6bcf8a758fd7748dd57',
        operator_revision='5ec5eaaee3c6375841643bacf5f4ed6568da872a',
        expected_operator_changes=['include/ubx/ep16_flag_pipeline.h','include/ubx/operator_full_relay.h','include/ubx/receiver_engine.h','kernel/operator_head.cpp'],
        directory=r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server188\operator-full-bs512-rdma14-ready-cq-c6a432182e5d',
        first_trial=51201,bs=512,profile_mode='standard',clock_aligned=True,receiver_quiet_us=0,
        core_tracks_only=True,mixed_roles=True,trace_only=False,expected_full_abi=4,rdma_percent_requested=14)
    invoke=runpy.run_path(str(here/'operator_full_build_measure.py'))['invoke']
    with open('campaign.log','x',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        try:invoke(here/'operator_full_assist_detail.py',a,'campaign.json')
        except SystemExit as e:code=e.code
        except Exception:
            traceback.print_exc();code=1
    journal=Path('operator-full-assist-detail-'+revision[:12]+'.green.json')
    state=json.loads(journal.read_text(encoding='utf-8')) if journal.exists() else {}
    out={k:state.get(k) for k in ['phase','revision','passed','trace_directory','core_tracks_per_rank','standalone_cq_tracks','source_equivalence','timing']}
    out['attempts']=[]
    for item in state.get('attempts',[]):
        entry={k:item[k] for k in ['trial','passed','trace_count','operator_launched']}
        if not item['passed']:
            err=item.get('error','').lower()
            entry['phase']=next((v for v in ('cleanup','idle','calibrat','ssh','timeout') if v in err),'trial')
        out['attempts'].append(entry)
    out['npu_query']='required known idle before each attempt'
    out['cleanup_signal_count']=0
    for file in Path('.').glob('*release.green.log'):
        try:out['cleanup_signal_count']+=len(json.loads(file.read_bytes())['signals'])
        except (ValueError,KeyError):pass
    result=json.dumps(out,separators=(',',':'))
    assert len(result)<8000
    if code or state.get('phase')!='complete':
        print(result[:2600],file=sys.stderr);raise SystemExit(1)
    print(result)

if __name__=='__main__':main()
