"""32p URMA细分phase：固定BS128、七模式、T0/T1/C1，仅TileXR侧能力抽样。"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import time

from run_stage_capability_smokes import TEMPLATE_SHA,CANDIDATE,DEADLINE
from run_sized_dispatch_stage import adapt_host as adapt_sized_host
from run_full_statistics_diagnostic import SDK_COMMIT,SDK_LIBRARY_SHA
from bootstrap_ports import adapt_controller as safe_bootstrap_controller

WORKER_SHA='5658e5ffea5fa7b53035a10a019af5c5c0181d8f97ac940f14ae0146f066cdf9'
PLAN=[dict(mode=m,stages=s) for m,s in (
    ('full',['dispatch','gmm','combine']),('no-combine',['dispatch','gmm']),
    ('no-dispatch',['gmm','combine']),('no-dispatch-combine',['gmm']),
    ('dispatch',['dispatch']),('combine',['combine']),('dispatch-combine',['dispatch','combine']))]


def adapt_controller(controller):
    old="plan=[dict(id=requested['mode']+'-bs'+str(bs).zfill(4),mode=requested['mode'],tokens=bs,routing='balanced',policy=policy) for bs in batches]"
    assert controller.count(old)==1
    controller=controller.replace(old,"plan=[dict(id=entry['mode']+'-bs0128',mode=entry['mode'],tokens=128,routing='balanced',policy=policy,stages=entry['stages']) for entry in requested['mode_plan']]")
    assert controller.count('range(12)')==1 and controller.count('port+147>=65536')==1
    controller=controller.replace('range(12)','range(14)').replace('port+147>=65536','port+151>=65536')
    return safe_bootstrap_controller(controller,14)


def adapt_host(host,sdk):
    host=adapt_sized_host(host,sdk)
    assert host.count("CONFIG['stages']")==1
    host=host.replace("CONFIG['stages']","case['stages']")
    marker="        if CONFIG.get('dispatch_urma_write'):args.append('--dispatch-urma-write')"
    assert host.count(marker)==1
    host=host.replace(marker,marker+"\n        if CONFIG.get('phase_trace'):args.append('--dispatch-phase')")
    marker="                        measurement=record['measurement']";assert host.count(marker)==1
    checks="""                        assert record.get('dispatch_phase_requested') is True
                        trace=record.get('phase_trace') or {}
                        assert trace.get('source')=='urma_device_phase' and trace.get('op_mode')==case['mode']
                        assert trace.get('stage_exclusion')=='PASS' and trace.get('complete') is True
                        assert trace.get('dropped')==0 and trace.get('lanes')==96 and trace.get('records',0)>0
                        assert trace.get('aligned_clock_coordinates')=='rank0'
                        phase_file=path.parent/'phase-trace'/'case000_bs128'/trace['file']
                        assert phase_file.is_file() and json.loads(phase_file.with_suffix('.json').read_text())==trace
                        assert record['measurement'].get('timer')==bool(timer)
"""
    host=host.replace(marker,checks+marker)
    assert host.count('seconds=min(600,')==1
    return host.replace('seconds=min(600,','seconds=min(1200,')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式JSON：enable_phase默认false，本专用抽样须显式true；preflight_only默认false，true仅CPU预检；固定BS128/URMA6/七模式/T0/T1/C1，09:30截止')
    args=parser.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert config.get('deadline_epoch',DEADLINE)==DEADLINE
    assert config.get('enable_phase',False) is True,'phase stays disabled unless enable_phase=true'
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    covered=[]
    for iteration in (1,2):
        previous=json.loads((runs/f'pr3-pod2-sized-urma-full-probe-20261213/{iteration}/execution/sized-urma-full-summary.json').read_text(encoding='utf-8'))
        assert previous['status']=='PASS' and previous['transport']=='urma6' and previous['cleanup_confirmed']
        assert previous['native_mte_output_sha256_match'] and previous['candidate']==CANDIDATE and previous['sdk_commit']==SDK_COMMIT
        assert previous['world_size']==32 and previous['worker_sha256']=='bd90ee2726ef89a03720dd96750786df8573554ef2c034ec2ac526bca3606ac4'
        covered.extend(previous.get('batches',[previous.get('bs')]))
    assert sorted(covered)==[32,64,128,256,512,1024]
    # 6+2失败独立保留；仅确认其拥有的运行器已返回，当前空闲再由控制器六次复核。
    stopped=json.loads((runs/'pr3-pod2-sized-urma-full-probe-20261213/4/execution/R1/nodes.json').read_text(encoding='utf-8'))['nodes']
    assert len(stopped)==4 and all(n['status']=='FAIL' and n['exit_code']==1 for n in stopped)
    assert all(all(v=='idle' for v in n['occupancy_after'].values()) for n in stopped)
    source=(runs/'pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==TEMPLATE_SHA
    worker=Path(__file__).with_name('pod2_raw_phase_worker.py').read_text(encoding='utf-8');assert hashlib.sha256(worker.encode()).hexdigest()==WORKER_SHA
    marker="mode='dispatch';transport='mte';stages=['dispatch']";assert source.count(marker)==1
    prefix=source[:source.index(marker)].replace("PAYLOAD['worker']=STAGE_WORKER","STAGE_WORKER=NEW_WORKER\nPAYLOAD['worker']=STAGE_WORKER")
    setup=dict(__name__='raw_phase_setup',__file__=str(output/'setup.py'),NEW_WORKER=worker)
    exec(compile(prefix,'verified-stage-setup','exec'),setup)
    sdk=setup['sdk'];assert sdk['sdk_commit']==SDK_COMMIT and sdk['sdk_library_sha256']==SDK_LIBRARY_SHA
    layout=json.loads((runs/'pr3-pod2-dispatch-layout-capacity-20261213/1/execution/layout-capacity.json').read_text(encoding='utf-8'))
    entry=next(r for r in layout['rows'] if r['world_size']==32 and r['capacity']==1024 and r['dispatch'])
    workspace=entry['registration_required_bytes']-(4<<20)
    payload=setup['PAYLOAD'];payload['host']=adapt_host(payload['host'],sdk);controller=adapt_controller(setup['controller'])
    compile(payload['host'],'raw-phase-host','exec');compile(controller,'raw-phase-controller','exec')
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='32p-raw-phase-preflight',bs=128,modes=[p['mode'] for p in PLAN],timer_cases=14,
            worker_sha256=WORKER_SHA,host_adaptation='PASS',controller_adaptation='PASS',bootstrap_case_capacity=14,
            sdk_commit=SDK_COMMIT,npu_workloads_started=False,host_commands_run=False)),flush=True)
        return
    assert time.time()<DEADLINE-360,'deadline too close; do not launch'
    phase=output/'R1';phase.mkdir()
    requested=dict(backend='tilexr',transport='urma6',trial='R1',mode='raw-phase',mode_plan=PLAN,stages=[],batches=[128],
        dispatch_urma_write=True,phase_trace=True,deadline_epoch=DEADLINE,expected_workspace=workspace,
        **{k:sdk[k] for k in ('sdk_commit','sdk_library_sha256','test_source_commit','host_publish_dir')})
    (output/'phase-status.json').write_text(json.dumps(dict(stage='running',bs=128,modes=[p['mode'] for p in PLAN],phase_trace=True))+'\n',encoding='utf-8')
    namespace=dict(__name__='raw_phase_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested)
    exec(compile(controller,'raw-phase-controller','exec'),namespace)
    with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
    window=json.loads((phase/'mode-window-summary.json').read_text(encoding='utf-8'))
    assert window['status']=='PASS' and len(window['cases'])==14 and window['worker_sha256']==WORKER_SHA
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    verify="""import json
from pathlib import Path
root=Path(CONTROL);native=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/ep32-perf-full-mte-A1-bdcb18463a')
baseline=json.loads((native/'summary.json').read_text());assert baseline['status']=='PASS' and baseline['candidate']==CANDIDATE and baseline['backend']=='native' and baseline['world_size']==32
hashes=json.loads((native/'output-hashes.json').read_text());cases=[]
for node in range(4):
 n=json.loads((root/f'node{node}-result.json').read_text());assert n['status']=='PASS' and n['cleanup_confirmed'] and n['cases_verified']==14 and n['ranks_verified']==8
 assert all(v=='idle' for v in n['occupancy_after'].values())
for entry in PLAN:
 for timer in (0,1):
  name=entry['mode']+'-bs0128-t'+str(timer);counts=[]
  for rank in range(32):
   r=json.loads((root/f'node{rank//8}'/name/f'rank{rank:04d}_benchmark.json').read_text());t=r['phase_trace']
   assert r['dispatch_phase_requested'] and r['measurement']['timer']==bool(timer) and len(r['measurement']['samples'])==30
   assert t['source']=='urma_device_phase' and t['op_mode']==entry['mode'] and t['stage_exclusion']=='PASS'
   assert t['complete'] and t['dropped']==0 and t['lanes']==96 and t['aligned_clock_coordinates']=='rank0' and t['records']>0
   if entry['mode']=='full':assert r['comparison_reference']['sha256']==hashes['full-bs0128-t'+str(timer)][str(rank)]
   counts.append(t['records'])
  cases.append(dict(op_mode=entry['mode'],timer=timer,ranks_verified=32,lanes_per_rank=96,minimum_records=min(counts),maximum_records=max(counts),dropped=0,stage_exclusion='PASS',complete=True))
print(json.dumps(dict(status='PASS',cases=cases,cleanup_confirmed=True,full_native_mte_output_match=True)),flush=True)
"""
    prelude='CONTROL='+repr(window['control_dir'])+'\nCANDIDATE='+repr(CANDIDATE)+'\nPLAN='+repr(PLAN)+'\n'
    with DirectSSH(output/'phase-verification-logs',HELPER) as ssh:proof=ssh.run('7.248.102.65',remote_script(verify,prelude),'verify-raw-phase-matrix',timeout=60)
    assert proof.get('status')=='PASS' and len(proof['cases'])==14 and proof['cleanup_confirmed'],proof
    report=dict(status='PASS',world_size=32,bs=128,timers=[0,1],clock=1,align_mode='at-first',phase_source='urma_device_phase',
        transport='urma6',dispatch_urma_write=True,candidate=CANDIDATE,sdk_commit=SDK_COMMIT,worker_sha256=WORKER_SHA,
        control_dir=window['control_dir'],cases=proof['cases'],cleanup_confirmed=True,full_native_mte_output_match=True,
        formal_abba_completed=False,root_cause_closed=False,scope='TileXR seven-mode phase capability only; no Native phase pairing; other BS/profiles not implied')
    (output/'raw-phase-capability-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    (output/'phase-status.json').write_text(json.dumps(report)+'\n',encoding='utf-8');print(json.dumps(report),flush=True)


if __name__=='__main__':main()
