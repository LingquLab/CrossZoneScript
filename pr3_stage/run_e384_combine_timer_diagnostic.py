"""回到E384：固定BS32的Combine timer有界诊断，保存原异常与lane原值。"""
import argparse
import ast
import concurrent.futures
import contextlib
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import traceback

import run_urma_stage_performance as stage
from run_queued64_full import BASE_SHA
from timer_store_drain_overlay import DISPATCH_TIMER_HEADER, DISPATCH_TIMER_SHA


REMOTE=r'''
import json,types
from pathlib import Path
root=Path('/run/deepep-tilexr-pr3/out')/RUN_ID
config=json.loads((root/'config.json').read_text())
assert config['run_id']==RUN_ID and config['candidate']==CANDIDATE and config['worker_sha256']==WORKER_SHA
paths=sorted((root/'samples').glob('combine-timer-invalid-rank*.json'));assert len(paths)<=8
invalid=[]
for p in paths:
 assert p.stat().st_size<131072
 row=json.loads(p.read_text());assert row['decoder_error_preserved'] is True
 invalid.append(row)
trace_paths = sorted((root/'samples').glob('combine-trace-invalid-rank*.json'))
assert len(trace_paths) <= 8
trace_records = []
for p in trace_paths:
 assert p.stat().st_size < 32768
 row = json.loads(p.read_text())
 assert row['decoder_error_preserved'] is True
 trace_records.append(row)
witness_paths = sorted((root/'samples').glob('combine-trace-witness-rank*.json'))
assert len(witness_paths) <= 8
witness_records = []
for p in witness_paths:
 assert p.stat().st_size < 8192
 witness_records.append(json.loads(p.read_text()))
resource=types.ModuleType('resources');exec(compile(RESOURCE_CODE,'resource','exec'),resource.__dict__)
result=root/'result.json';saved=json.loads(result.read_text()) if result.exists() else {}
overlay=[]
for path in sorted((root/'samples').glob('timer-store-drain-rank*.json')):
 assert path.stat().st_size<16384;overlay.append(json.loads(path.read_text()))
installed_header_sha256 = None
if overlay:
 import hashlib
 installed=Path('/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm/include/deep_gemm/mega_moe_timer_device.hpp')
 if installed.is_file():
  installed_header_sha256=hashlib.sha256(installed.read_text().encode()).hexdigest()
print(json.dumps(dict(status='PASS',npu_workloads_started=False,invalid_timer_records=invalid,
 trace_invalid_records=trace_records, witness_records=witness_records, timer_overlay_records=overlay,
 installed_timer_header_sha256=installed_header_sha256,
 node_result={k:saved[k] for k in ('status','exit_code','cleanup_confirmed','ranks_verified','cases_verified','npu_workloads_started') if k in saved},
 resource=resource.snapshot())),flush=True)
'''


def read_node_evidence(runs,output,active):
    source=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    values=dict(RUN_ID=active['run_id'],CANDIDATE=stage.CANDIDATE,WORKER_SHA=active['worker_sha256'],RESOURCE_CODE=payload['resource'])
    with DirectSSH(output/'diagnostic-evidence-logs',HELPER) as ssh:
        def query(host):return ssh.run(host,remote_script(REMOTE,''.join(k+'='+repr(v)+'\n' for k,v in values.items())),'timer-'+host.rsplit('.',1)[1],timeout=60)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:return list(pool.map(query,['7.248.102.'+str(i) for i in range(65,69)]))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file', type=Path, required=True, help='显式JSON可选capture_trace_lanes、timer_end_witness、timer_store_drain_probe、skip_open_end_clear（须开启capture_trace_lanes），默认均为false。stop_at_epoch默认当前时间加900秒。固定E384/32p/Combine URMA6/BS32/C1/at-first，Host最多300秒。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config) <= {'timer_store_drain_probe', 'capture_trace_lanes', 'timer_end_witness', 'skip_open_end_clear', 'stop_at_epoch'}
    store_probe=config.get('timer_store_drain_probe',False);assert type(store_probe) is bool
    trace_lanes = config.get('capture_trace_lanes', False)
    assert type(trace_lanes) is bool and not (trace_lanes and store_probe)
    witness = config.get('timer_end_witness', False)
    assert type(witness) is bool and (not witness or trace_lanes)
    skip_open_end_clear = config.get('skip_open_end_clear', False)
    assert type(skip_open_end_clear) is bool and (not skip_open_end_clear or trace_lanes)
    cutoff = config.get('stop_at_epoch', int(time.time()) + 900)
    assert type(cutoff) is int and time.time() + 360 < cutoff, 'BS32/T1诊断已到时限'
    timers = [1] if trace_lanes else [0, 1]
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    if trace_lanes:
        last = json.loads((runs/'pr3-pod2-e384-remaining-cases-20261214/9/execution/e384-case-summary.json').read_text(encoding='utf-8'))
        assert last['workload_status'] == 'PASS' and last['safe_to_continue'] and (last['bs'], last['timer']) == (1024, 1)
    proof=json.loads((runs/'pr3-pod2-e192-cancelled-stage6-evidence-20261214/1/execution/cancelled-stage6-evidence.json').read_text(encoding='utf-8'))
    a,b=proof['phases'];assert a['trial']=='A1' and b['trial']=='B1' and b['active'] is None
    assert len(a['nodes'])==4
    for n in a['nodes']:
        assert n['result.json']['cleanup_confirmed'] and n['final_cleanup_records']==8
        assert n['resource']['all_idle'] and not n['resource']['controller_pids'] and not n['resource']['controller_scan_uncertain']
        assert not n['target_named_processes_and_descendants'] and not n['device_processes'] and not n['process_scan_uncertain']
    if store_probe:
        api=json.loads((runs/'pr3-pod2-e384-timer-store-api-20261214/1/execution/timer-store-api-evidence.json').read_text(encoding='utf-8'))
        assert api['status']=='PASS' and api['timer_header_matches_blue'] and api['timer_header_sha256']=='6e8b139e3e56f06d8819608e49cfce5f9a092ee2b1110330c3cb1962fe8bad7a'
        assert api['container_image']=='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
        previous=json.loads((runs/'pr3-pod2-e384-diagnostic2-failure-evidence-20261214/1/execution/failed-window-evidence.json').read_text(encoding='utf-8'))
        assert previous['window_identity']['run_id']=='ep32-perf-combine-urma6-R1-95e7b6b115'
        for n in previous['nodes']:
            assert n['resource']['all_idle'] and not n['target_named_processes_and_descendants'] and not n['device_processes'] and not n['process_scan_uncertain']
    params=output/'window-args.json';params.write_text(json.dumps(dict(op_mode='combine',batches=[32],timers=timers,
        launch_deadline_epoch=min(cutoff, int(time.time())+900), preflight_only=False,collect_saved=False,
        verify_prelaunch_resources=True,combine_timer_diagnostic=True,timer_store_drain_probe=store_probe,
        capture_trace_lanes=trace_lanes,timer_end_witness=witness,skip_open_end_clear=skip_open_end_clear))+'\n',encoding='utf-8')
    state_path=output/'e384-combine-diagnostic-state.json'
    state_path.write_text(json.dumps(dict(stage='RUNNING_OR_WAITING_FOR_ADMISSION',num_experts=384,batches=[32],timers=timers,window_seconds=300))+'\n',encoding='utf-8')
    original=sys.argv;error=None;error_detail=None;error_origin=None
    try:
        sys.argv=[stage.__file__,'--args-file',str(params)]
        with (output/'stage-wrapper.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):stage.main()
    except BaseException as caught:
        error=type(caught).__name__;error_detail=str(caught)[:400]
        if isinstance(caught,SyntaxError):error_origin=dict(file=Path(caught.filename).name,line=caught.lineno)
        (output/'stage-exception.log').write_text(traceback.format_exc(),encoding='utf-8')
    finally:sys.argv=original
    summary_path=output/'stage-performance-summary.json'
    if error is None:
        window=json.loads(summary_path.read_text(encoding='utf-8'))
        assert window['status']=='PASS' and window['num_experts']==384 and window['cleanup_confirmed'] and len(window['cases'])==len(timers)
        report=dict(status='PASS',purpose='bounded E384 Combine timer diagnostic; not accepted performance matrix progress',workload_status='PASS',
            npu_workloads_started=True,formal_performance_eligible=False,num_experts=384,batches=[32],window=window,
            conclusion='旧异常在本有界窗口未复现；不据此声称根因已关闭')
    else:
        phase=output/'combine';active_path=phase/'active-window.json'
        if not active_path.exists():
            report=dict(status='PASS',purpose='E384 diagnostic admission failure evidence; not workload PASS',workload_status='FAIL',
                npu_workloads_started=False,formal_performance_eligible=False,error=error,error_detail=error_detail,error_origin=error_origin,active_window_exists=False)
        else:
            active=json.loads(active_path.read_text(encoding='utf-8'))
            assert active['candidate']==stage.CANDIDATE and active['backend']=='tilexr' and active['transport']=='urma6'
            assert active['batches'] == [32] and active['timer_order'] == timers
            assert re.fullmatch('ep32-perf-combine-urma6-R1-[0-9a-f]{10}',active['run_id'])
            nodes=read_node_evidence(runs,output,active)
            launched=any(n.get('node_result',{}).get('npu_workloads_started') is True for n in nodes)
            report=dict(status='PASS',purpose='E384 diagnostic failure evidence; workload FAIL preserved',workload_status='FAIL',
                npu_workloads_started=True if launched else None,formal_performance_eligible=False,error=error,error_detail=error_detail,error_origin=error_origin,active_window_exists=True,
                run_id=active['run_id'],num_experts=384,worker_sha256=active['worker_sha256'],nodes=nodes)
    state_path.write_text(json.dumps(dict(stage='DIAGNOSTIC_TERMINAL',workload_status=report['workload_status']))+'\n',encoding='utf-8')
    report['timer_store_drain_probe']=store_probe
    report['capture_trace_lanes'] = trace_lanes
    report['timer_end_witness'] = witness
    report['skip_open_end_clear'] = skip_open_end_clear
    if (witness or skip_open_end_clear) and (output/'combine/active-window.json').exists():
        if 'nodes' not in report:
            active = json.loads((output/'combine/active-window.json').read_text(encoding='utf-8'))
            report['nodes'] = read_node_evidence(runs, output, active)
        overlay = [row for node in report['nodes'] for row in node.get('timer_overlay_records', [])]
        witness_rows = [row for node in report['nodes'] for row in node.get('witness_records', [])]
        report['overlay_header_sha256'] = sorted({row['overlay_header_sha256'] for row in overlay})
        report['overlay_observed_ranks'] = sorted(row['rank'] for row in overlay)
        report['overlay_base_matches'] = bool(overlay) and all(
            row['base_header_sha256'] == DISPATCH_TIMER_SHA and row['timer_header'] == DISPATCH_TIMER_HEADER
            and row['skip_open_end_clear'] == skip_open_end_clear
            for row in overlay)
        if witness:
            report['witness_observed_ranks'] = sorted(row['rank'] for row in witness_rows)
            report['witness_sampled_nonzero'] = sum(row['sampled_nonzero'] for row in witness_rows)
            report['witness_mismatched_lanes'] = sum(row['mismatched_lanes'] for row in witness_rows)
            report['witness_disagreements'] = [row for row in witness_rows if row['mismatched_lanes']][:8]
    if store_probe and (output/'combine/active-window.json').exists():
        if 'nodes' not in report:
            active=json.loads((output/'combine/active-window.json').read_text(encoding='utf-8'))
            report['nodes']=read_node_evidence(runs,output,active)
        report['installed_headers_unchanged']=all(n.get('installed_timer_header_sha256')=='6e8b139e3e56f06d8819608e49cfce5f9a092ee2b1110330c3cb1962fe8bad7a' for n in report['nodes'])
        rows=[r for n in report['nodes'] for r in n.get('timer_overlay_records',[])]
        report['overlay_rank_records']=len(rows)
        report['overlay_identity_verified']=(sorted(r['rank'] for r in rows)==list(range(32)) and all(
            r['base_header_sha256']=='6e8b139e3e56f06d8819608e49cfce5f9a092ee2b1110330c3cb1962fe8bad7a' and
            r['overlay_header_sha256']=='e4d52b49a61227a87b0e7a43f1d766679539c2c3e652c3e17f66dc62efc63232' and
            r['host_extension_sha256']=='219437f600bfbc449ceb9a522c4899dcc2aca4cc95a193ff95546bad4f11370d' for r in rows))
    (output/'e384-combine-diagnostic-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    if trace_lanes:
        for node in report.get('nodes', []):
            rows = node.pop('trace_invalid_records', [])
            node['trace_invalid_ranks'] = [row['rank'] for row in rows]
            node['trace_invalid_records'] = [dict(row, lanes=row['lanes'][:2]) for row in rows[:2]]
            rows = node.pop('invalid_timer_records', [])
            node['invalid_combine_sample_ranks'] = [row['rank'] for row in rows]
            if witness or skip_open_end_clear:
                node['invalid_combine_sample_records'] = [dict(row, invalid_lanes=row['invalid_lanes'][:2]) for row in rows[:2]]
            node.pop('witness_records', None)
            if witness or skip_open_end_clear:
                node.pop('timer_overlay_records', None)
    assert len(json.dumps(report).encode())<40000
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
