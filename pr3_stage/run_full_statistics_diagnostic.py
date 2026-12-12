TEMPLATE_SHA='6678d435d6be98e54d7ada1295ef78acea20e7086c97d5d335a49fe104c8ff8a'
MODULE_SHA='bb291091c83ba8b5d1b2124f18598ee71c0574377e3d6d0ab9c6d8675ee3bc50'
WORKER_SHA='c1678080b82a9f479b133bfacbed186fcbdd627b65e51e03352d8161b9baf572'
"""32p URMA Dispatch full的统计指针对照；固定候选、固定存储和原有验收条件。"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import time

from full_statistics_diagnostic import inject_worker

DEADLINE=1797125400
SDK_COMMIT='11e3d086e1bafee2fa230ad4f28f89c706527b65'
SDK_LIBRARY_SHA='3d4de632cf389ac05bcc8824788683efcf99d54ac1a6f08b9a6b0911039701a0'


def adapt_host(host):
    marker="        if CONFIG.get('dispatch_urma_write'):args.append('--dispatch-urma-write')"
    assert host.count(marker)==1
    host=host.replace(marker,"        args+=['--diagnostic-stats',CONFIG['diagnostic_stats_policy']]\n"+marker)
    marker="                        measurement=record['measurement']"
    assert host.count(marker)==1
    proof="""                        proof=record.get('diagnostic_stats') or {}
                        assert proof.get('policy')==CONFIG['diagnostic_stats_policy']
                        assert proof.get('measurement_kernel_calls')==40 and proof.get('delta_verified') is True
                        assert proof.get('reused_existing_storage') is True and proof.get('new_measurement_stats_allocations')==0
"""
    host=host.replace(marker,proof+marker)
    assert host.count('seconds=min(1800,')==1
    return host.replace('seconds=min(1800,','seconds=min(600,')


def write(path,value):
    path.write_bytes((json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode('utf-8'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式参数JSON；固定65–68、BS32/1024、T0/T1/C1，09:30截止')
    args=parser.parse_args()
    config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert config.get('deadline_epoch',DEADLINE)==DEADLINE
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    prior=json.loads((runs/'pr3-pod2-auto-ports-phase-capability-20261213/3/execution/capability-smoke-summary.json').read_text(encoding='utf-8'))
    assert prior['status']=='PASS' and len(prior['capabilities'])==3
    assert prior['world_size']==32 and prior['candidate']=='718e93f0fdfb5ff2d759bb2463849f94593a6a0a'
    assert prior['worker_sha256']=='b43e456db13296bfdbf60e371d98019ffe002b31db630f4a2259a40ed5bb24a6'
    assert all(p['all_windows_cleanup_confirmed'] and p['reference_agreement'] for p in prior['capabilities'])
    source=(runs/'pr3-pod2-sized-dispatch-regression-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==TEMPLATE_SHA
    marker="requested=dict(backend='tilexr',transport='mte',trial='R1'"
    assert source.count(marker)==1
    prefix=source[:source.index(marker)]
    setup=dict(__name__='statistics_setup',__file__=str(output/'setup.py'))
    exec(compile(prefix,'verified-sized-setup','exec'),setup)
    sdk=setup['sdk'];assert sdk['sdk_commit']==SDK_COMMIT and sdk['sdk_library_sha256']==SDK_LIBRARY_SHA
    payload=setup['PAYLOAD'];controller=setup['controller']
    module_source=Path(__file__).with_name('full_statistics_diagnostic.py').read_text(encoding='utf-8')
    assert hashlib.sha256(module_source.encode()).hexdigest()==MODULE_SHA
    payload['worker']=inject_worker(payload['worker'],module_source)
    worker_sha=hashlib.sha256(payload['worker'].encode()).hexdigest();assert worker_sha==WORKER_SHA
    payload['host']=adapt_host(payload['host']);compile(payload['host'],'statistics-host','exec')
    completed=[]
    for policy in ('retained','none'):
        assert time.time()<DEADLINE-360,'deadline too close for another diagnostic window'
        phase=output/policy;phase.mkdir()
        write(output/'phase-status.json',dict(stage='running',stats_policy=policy,completed_policies=[p['stats_policy'] for p in completed]))
        # 两组使用相同trial与顺序；各窗口仍由UUID分配独立目录和端口。
        requested=dict(backend='tilexr',transport='mte',trial='R1',dispatch_urma_write=True,batches=[32,1024],deadline_epoch=DEADLINE,
            expected_workspace=setup['expected_workspace'],diagnostic_stats_policy=policy,
            **{k:sdk[k] for k in ('sdk_commit','sdk_library_sha256','test_source_commit','host_publish_dir')})
        namespace=dict(__name__='statistics_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested)
        exec(compile(controller,'statistics-window-controller','exec'),namespace)
        with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
        summary=json.loads((phase/'full-window-summary.json').read_text(encoding='utf-8'))
        assert summary['status']=='PASS' and len(summary['cases'])==4 and summary['worker_sha256']==WORKER_SHA
        from direct_ssh import DirectSSH
        from session_ssh import HELPER
        from deploy_four_direct import remote_script
        verify="""import json
from pathlib import Path
root=Path(CONTROL);native=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/ep32-perf-full-mte-A1-bdcb18463a')
baseline=json.loads((native/'summary.json').read_text());assert baseline['status']=='PASS' and baseline['candidate']=='718e93f0fdfb5ff2d759bb2463849f94593a6a0a' and baseline['backend']=='native' and baseline['transport']=='mte' and baseline['world_size']==32
actual=json.loads((root/'output-hashes.json').read_text());expected=json.loads((native/'output-hashes.json').read_text())
assert len(actual)==4 and all(actual[k]==expected[k] for k in actual),'native reference output mismatch'
for node in range(4):
 row=json.loads((root/f'node{node}-result.json').read_text());assert row['status']=='PASS' and row['cleanup_confirmed'] and row['cases_verified']==4 and row['ranks_verified']==8
 assert all(v=='idle' for v in row['occupancy_after'].values())
print(json.dumps(dict(native_reference_sha256_match=True,cleanup_confirmed=True,rank_cases_verified=128)))
"""
        with DirectSSH(phase/'reference-logs',HELPER) as ssh:proof=ssh.run('7.248.102.65',remote_script(verify,'CONTROL='+repr(summary['control_dir'])+'\n'),'verify-statistics-reference',timeout=45)
        assert proof.get('native_reference_sha256_match') and proof.get('cleanup_confirmed'),proof
        completed.append(dict(status='PASS',stats_policy=policy,world_size=32,batches=[32,1024],timers=[0,1],clock=1,align_mode='at-first',warmups=10,iterations=30,
            measurement_kernel_calls_per_case=40,retained_storage_in_both_policies=True,worker_sha256=WORKER_SHA,
            control_dir=summary['control_dir'],native_reference_sha256_match=True,cleanup_confirmed=True))
        write(output/'completed-statistics-policies.json',completed)
    report=dict(status='PASS',purpose='URMA Dispatch optional statistics diagnosis',policies=completed,
        sdk_commit=SDK_COMMIT,sdk_library_sha256=SDK_LIBRARY_SHA,worker_sha256=WORKER_SHA,
        root_cause_closed=False,formal_abba_completed=False,note='两组只区分运行时统计参数；通过不能改写历史失败或视为根因已修复')
    write(output/'full-statistics-diagnostic-summary.json',report);write(output/'phase-status.json',report);print(json.dumps(report),flush=True)


if __name__=='__main__':main()
