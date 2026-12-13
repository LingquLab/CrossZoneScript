"""固定候选的URMA Dispatch+URMA6/6+2 full缺项验证；不重跑失败MTE Combine。"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import time

from run_full_statistics_diagnostic import TEMPLATE_SHA,SDK_COMMIT,SDK_LIBRARY_SHA,DEADLINE
from bootstrap_ports import adapt_controller as safe_bootstrap_controller

WORKER_SHA='bd90ee2726ef89a03720dd96750786df8573554ef2c034ec2ac526bca3606ac4'
CANDIDATE='718e93f0fdfb5ff2d759bb2463849f94593a6a0a'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式JSON；transport默认urma6；batches默认[1024]；continue_remaining默认false；retry_bind_failure默认false，显式true绑定已确认bind失败并避开客户端临时端口；preflight_only默认false；固定T0/T1/C1，09:30截止')
    args=parser.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert config.get('deadline_epoch',DEADLINE)==DEADLINE
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    transport=config.get('transport','urma6');assert transport in ('urma6','urma6p2')
    retry_bind=config.get('retry_bind_failure',False)
    if retry_bind:
        assert transport=='urma6p2'
        audit=json.loads((runs/'pr3-pod2-urma6p2-full-failure-evidence-20261213/2/execution/partial-reference-bootstrap-evidence.json').read_text(encoding='utf-8'))
        assert audit['status']=='PASS' and audit['npu_workloads_started'] is False and len(audit['nodes'])==4
        assert all(n['original_window_status']=='FAIL' and len(n['partial_cases'])==3 for n in audit['nodes'])
        assert any('Server side bind 41300 failed' in line for n in audit['nodes'] for line in n['first_sdk_errors'])
    batches=config.get('batches',[1024])
    assert isinstance(batches,list) and batches and len(batches)==len(set(batches))
    assert all(type(bs) is int and bs in (32,64,128,256,512,1024) for bs in batches)
    if batches!=[1024] or transport=='urma6p2':
        assert config.get('continue_remaining') is True
        if transport=='urma6':assert 1024 not in batches
        full=json.loads((runs/'pr3-pod2-sized-urma-full-probe-20261213/1/execution/sized-urma-full-summary.json').read_text(encoding='utf-8'))
        assert full['status']=='PASS' and full['bs']==1024 and full['transport']=='urma6' and full['cleanup_confirmed']
        assert full['candidate']==CANDIDATE and full['sdk_commit']==SDK_COMMIT and full['worker_sha256']==WORKER_SHA
    if transport=='urma6p2':
        rest=json.loads((runs/'pr3-pod2-sized-urma-full-probe-20261213/2/execution/sized-urma-full-summary.json').read_text(encoding='utf-8'))
        assert rest['status']=='PASS' and rest['batches']==[32,64,128,256,512] and rest['transport']=='urma6'
        assert rest['cleanup_confirmed'] and rest['native_mte_output_sha256_match'] and rest['worker_sha256']==WORKER_SHA
        assert rest['candidate']==CANDIDATE and rest['sdk_commit']==SDK_COMMIT
    previous=json.loads((runs/'pr3-pod2-sized-dispatch-stage-isolation-20261213/4/execution/sized-stage-summary.json').read_text(encoding='utf-8'))
    assert previous['status']=='PASS' and previous['op_mode']=='dispatch-combine' and previous['transport']=='urma6' and previous['cleanup_confirmed']
    assert previous['candidate']==CANDIDATE and previous['sdk_commit']==SDK_COMMIT
    source=(runs/'pr3-pod2-sized-dispatch-regression-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==TEMPLATE_SHA
    marker="requested=dict(backend='tilexr',transport='mte',trial='R1'";assert source.count(marker)==1
    setup=dict(__name__='sized_urma_full_setup',__file__=str(output/'setup.py'))
    exec(compile(source[:source.index(marker)],'verified-sized-setup','exec'),setup)
    sdk=setup['sdk'];assert sdk['sdk_commit']==SDK_COMMIT and sdk['sdk_library_sha256']==SDK_LIBRARY_SHA
    payload=setup['PAYLOAD'];assert hashlib.sha256(payload['worker'].encode()).hexdigest()==WORKER_SHA
    host=payload['host'];assert host.count('seconds=min(1800,')==1
    window_seconds=600 if len(batches)==1 else 1200
    payload['host']=host.replace('seconds=min(1800,',f'seconds=min({window_seconds},')
    controller=safe_bootstrap_controller(setup['controller'],len(batches)*2) if retry_bind else setup['controller']
    compile(payload['host'],'urma-full-host','exec');compile(controller,'urma-full-controller','exec')
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='sized-urma-full-preflight',transport=transport,batches=batches,worker_sha256=WORKER_SHA,
            expected_workspace_bytes=setup['expected_workspace'],sdk_commit=SDK_COMMIT,host_adaptation='PASS',
            bootstrap_port_policy='outside-client-ephemeral-range' if retry_bind else 'original',
            npu_workloads_started=False,host_commands_run=False)),flush=True)
        return
    assert time.time()<DEADLINE-360,'deadline too close; do not launch'
    phase=output/'R1';phase.mkdir()
    requested=dict(backend='tilexr',transport=transport,trial='R1',dispatch_urma_write=True,batches=batches,deadline_epoch=DEADLINE,
        expected_workspace=setup['expected_workspace'],**{k:sdk[k] for k in ('sdk_commit','sdk_library_sha256','test_source_commit','host_publish_dir')})
    (output/'phase-status.json').write_text(json.dumps(dict(stage='running',mode='full',transport=transport,dispatch_urma_write=True))+'\n',encoding='utf-8')
    namespace=dict(__name__='sized_urma_full_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested)
    exec(compile(controller,'urma-full-controller','exec'),namespace)
    with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
    window=json.loads((phase/'full-window-summary.json').read_text(encoding='utf-8'))
    assert window['status']=='PASS' and len(window['cases'])==len(batches)*2 and window['worker_sha256']==WORKER_SHA and window['candidate']==CANDIDATE
    assert {(c['bs'],c['timer']) for c in window['cases']}=={(bs,t) for bs in batches for t in (0,1)}
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    verify="""import json
from pathlib import Path
root=Path(CONTROL);native=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/ep32-perf-full-mte-A1-bdcb18463a')
baseline=json.loads((native/'summary.json').read_text());assert baseline['status']=='PASS' and baseline['candidate']=='718e93f0fdfb5ff2d759bb2463849f94593a6a0a' and baseline['backend']=='native' and baseline['transport']=='mte' and baseline['world_size']==32
actual=json.loads((root/'output-hashes.json').read_text());expected=json.loads((native/'output-hashes.json').read_text())
assert len(actual)==CASE_COUNT and all(actual[k]==expected[k] for k in actual),'native MTE mathematical output reference mismatch'
for node in range(4):
 row=json.loads((root/f'node{node}-result.json').read_text());assert row['status']=='PASS' and row['cleanup_confirmed'] and row['cases_verified']==CASE_COUNT and row['ranks_verified']==8
 assert all(v=='idle' for v in row['occupancy_after'].values())
print(json.dumps(dict(native_mte_output_sha256_match=True,cleanup_confirmed=True)))
"""
    with DirectSSH(output/'reference-logs',HELPER) as ssh:proof=ssh.run('7.248.102.65',remote_script(verify,'CONTROL='+repr(window['control_dir'])+'\nCASE_COUNT='+repr(len(batches)*2)+'\n'),'verify-full-urma6-output',timeout=45)
    assert proof.get('native_mte_output_sha256_match') and proof.get('cleanup_confirmed'),proof
    report=dict(status='PASS',world_size=32,op_mode='full',dispatch_urma_write=True,transport=transport,batches=batches,timers=[0,1],clock=1,
        align_mode='at-first',candidate=CANDIDATE,sdk_commit=SDK_COMMIT,worker_sha256=WORKER_SHA,control_dir=window['control_dir'],
        native_mte_output_sha256_match=True,cleanup_confirmed=True,formal_abba_completed=False,root_cause_closed=False,
        statistics_policy='original full measurement passes stats=None; no diagnostic monkeypatch',
        scope='Only explicitly requested batches; Native MTE output reference, no Native same-Dispatch-algorithm performance pairing')
    if retry_bind:
        active=json.loads((phase/'active-window.json').read_text(encoding='utf-8'))
        report.update(bootstrap_port_policy=active['bootstrap_port_policy'],bootstrap_port=active['bootstrap_port'],
            client_ephemeral_range=active['client_ephemeral_range'],prior_failed_window_preserved=True)
    (output/'sized-urma-full-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    (output/'phase-status.json').write_text(json.dumps(report)+'\n',encoding='utf-8');print(json.dumps(report),flush=True)


if __name__=='__main__':main()
