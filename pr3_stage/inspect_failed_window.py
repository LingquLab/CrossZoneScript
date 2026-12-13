"""补查指定32p/64p失败窗；仅日志、落盘记录和进程身份，不重跑。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import sys

from run_queued64_full import CANDIDATE, SOURCE_SHA, WORKER_SHA, literal_assignments

SUBJECTS = {
    'e384_combine_diag3': dict(task='pr3-pod2-e384-combine-timer-diagnostic-20261214',iteration=3,
        phase='combine',run_id='ep32-perf-combine-urma6-R1-fbd470e276',host_start=65,count=4),
    'e384_combine_diag2': dict(task='pr3-pod2-e384-combine-timer-diagnostic-20261214',iteration=2,
        phase='combine',run_id='ep32-perf-combine-urma6-R1-95e7b6b115',host_start=65,count=4),
    'combine32': dict(task='pr3-pod2-resumed-urma-stage-performance-20261213', iteration=6,
        phase='combine', run_id='ep32-perf-combine-urma6-R1-6288681aa5', host_start=65, count=4),
    'b1_64': dict(task='pr3-green64-resumed-full-20261213', iteration=2,
        phase='window', run_id='ep64-perf-full-urma6-B1-fdc7dfae47', host_start=57, count=8),
    'native64_6p2': dict(task='pr3-green64-resumed-full-20261213', iteration=3,
        phase='window', run_prefix='ep64-perf-full-urma6p2-A1-', host_start=57, count=8),
    'tilexr64_6p2_bs64': dict(task='pr3-green64-resumed-full-20261213', iteration=5,
        phase='window', run_prefix='ep64-perf-full-urma6p2-B1-', host_start=57, count=8),
    'native64_urma_mte_small': dict(task='pr3-green64-native-urma-dispatch-small-20261213', iteration=2,
        phase='native-A1', run_prefix='ep64-native-urma-dispatch-full-mte-A1-', host_start=57, count=8),
    'native64_public_cq_queued': dict(task='pr3-green64-native-urma-dispatch-small-20261213', iteration=4,
        queued_attempt=True,run_prefix='ep64-native-urma-dispatch-full-mte-A1-',host_start=57,count=8),
    'e192_full_mte_a1': dict(task='pr3-pod2-e192-full-window-20261213',iteration=1,phase='window',
        run_id='ep32-e192-perf-full-mte-A1-a2ab6a8ad5',host_start=65,count=4,
        expected_candidate='6eecf7c3b0dbc57b4468be31de391053ed5d8201',
        expected_wheel='06ebbfd75e4b999f23614bea103aea27cd3f4375057e9a4e632ede4256b5a81b'),
}


def compact_node(node):
    """绿区保留完整选字段报告，跨区只返回有界摘要，避免重复导出大字段。"""
    result = {k: node[k] for k in ('host', 'observed_utc', 'root_exists',
        'final_cleanup_records', 'process_scan_uncertain') if k in node}
    for name in ('result.json', 'failed.json'):
        if name in node:
            result[name] = {k: v for k, v in node[name].items() if k not in ('occupancy_before', 'occupancy_after')}
    saved = node.get('result.json', {})
    for key in ('occupancy_before', 'occupancy_after'):
        occupancy = saved.get(key)
        result[key + '_all_idle'] = (all(v == 'idle' for v in occupancy.values())
            if isinstance(occupancy, dict) and set(occupancy) == {str(i) for i in range(8)} else None)
    result['file_times'] = {k: v for k, v in node.get('files', {}).items()
        if k in ('config.json', 'result.json', 'worker.log')}
    if 'shared_prelaunch_markers' in node:result['shared_prelaunch_markers']=node['shared_prelaunch_markers']
    resource = node.get('resource', {})
    result['resource'] = dict(all_idle=resource.get('all_idle'),
        cards={str(c.get('device')): ('idle' if c.get('idle') is True else
            ('busy' if c.get('query_rc') == 0 and c.get('pids') else 'unknown')) for c in resource.get('cards', [])},
        controller_count=len(resource.get('controller_pids', [])),
        controller_scan_uncertain=resource.get('controller_scan_uncertain'))
    cases = node.get('cases', [])
    result['saved_case_count'] = len(cases)
    result['cases'] = [{k: c[k] for k in ('case', 'records', 'local_ranks_match',
        'correctness_samples_passed', 'cleanup_flags_true', 'newest_record_utc','model_identity_192_verified') if k in c} for c in cases[:12]]
    log = node.get('log_scan', {})
    result['log_scan'] = {k: log[k] for k in ('total_bytes', 'scanned_bytes', 'complete',
        'matching_error_lines', 'event_count') if k in log}
    result['log_scan'].update(first_errors=[str(x)[:280] for x in log.get('first_errors', [])[:3]],
        primary_errors=[str(x)[:360] for x in log.get('primary_errors',[])[:6]],
        last_errors=[str(x)[:280] for x in log.get('last_errors', [])[:1]],
        traceback_frames=[str(x)[:220] for x in log.get('traceback_frames', [])[:2]],
        last_events=log.get('last_events', [])[-1:])
    processes = node.get('device_processes', [])
    result['device_process_count'] = len(processes)
    result['device_process_match_counts'] = {key: sum(p.get(key) is True for p in processes)
        for key in ('argv_contains_target_run', 'torch_spawn', 'master_address_matches',
                    'master_port_in_target_case_set', 'jit_cache_contains_target_run')}
    result['device_processes_sample'] = [{k: p[k] for k in ('pid', 'parent_pid', 'start_utc',
        'argv_contains_target_run', 'master_port_in_target_case_set', 'query_error') if k in p} for p in processes[:2]]
    result['device_process_query_errors'] = sum('query_error' in p for p in processes)
    matched = node.get('target_named_processes_and_descendants', [])
    result['target_named_process_count'] = len(matched)
    result['target_named_processes_sample'] = matched[:2]
    return result


def export_summary(report):
    exported = {key: value for key, value in report.items() if key != 'nodes'}
    exported['nodes'] = [compact_node(node) for node in report['nodes']]
    for name in ('nodes.json', 'nodes-with-records.json'):
        exported[name] = [{key: str(value)[:350] if key == 'reason' else value
            for key, value in row.items()} for row in report.get(name, [])]
    if len(json.dumps(exported).encode()) >= 50000:
        for node in exported['nodes']:
            log = node['log_scan']
            log.update(first_errors=[line[:200] for line in log['first_errors'][:1]],
                       last_errors=[], traceback_frames=[line[:180] for line in log['traceback_frames'][:1]])
            node['device_processes_sample'] = []
        exported['stdout_fields_compacted'] = True
    assert len(json.dumps(exported).encode()) < 55000, 'selected output too large; read saved evidence without rerun'
    return exported


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True,
        help='显式JSON subject=combine32/e384_combine_diag2/e384_combine_diag3/b1_64/native64_6p2/tilexr64_6p2_bs64/native64_urma_mte_small/native64_public_cq_queued/e192_full_mte_a1；固定失败窗，不接受任意run/主机，不启动NPU或清理进程。')
    args = parser.parse_args()
    config = json.loads(args.args_file.read_text(encoding='utf-8'))
    spec = SUBJECTS[config['subject']]
    output = args.args_file.resolve().parent
    runs = Path.cwd() / 'runs'
    execution=runs/spec['task']/str(spec['iteration'])/'execution'
    if spec.get('queued_attempt'):
        state=json.loads((execution/'candidate-queue-state.json').read_text(encoding='utf-8'))
        assert state['stage']=='STOPPED_WITH_UNVERIFIED_OR_WORKLOAD_EFFECTS'
        name=Path(state['window_directory']).name
        assert re.fullmatch(r'attempt[0-9]{3}',name)
        assert Path(state['window_directory']).resolve()==(execution/name).resolve()
        phase=execution/name/'native-A1'
    else:phase=execution/spec['phase']
    active = json.loads((phase / 'active-window.json').read_text(encoding='utf-8'))
    hosts = ['7.248.102.' + str(i) for i in range(spec['host_start'], spec['host_start'] + spec['count'])]
    assert active['hosts'] == hosts and active['candidate'] == spec.get('expected_candidate',CANDIDATE)
    if config['subject']=='e192_full_mte_a1':
        assert active['run_id']==spec['run_id']
        assert active['wheel_sha256']==spec['expected_wheel']
        assert (active['backend'],active['transport'],active['trial'])==('native','mte','A1')
        assert active['num_experts']==192 and active['worker_sha256']=='6dfe1edaba26b46ddb12fbfbe07854fcca5d09a0902c3f00c65375f1f10f48b5'
        assert active['timer_order']==[0,1] and [row['tokens'] for row in active['plan']]==[32,64,128,256,512,1024]
        assert all(row['mode']=='full' and row['policy']=='mte' for row in active['plan'])
    elif config['subject'] in ('native64_urma_mte_small','native64_public_cq_queued'):
        assert re.fullmatch(re.escape(spec['run_prefix'])+'[0-9a-f]{10}',active['run_id'])
        assert (active['backend'],active['transport'],active['trial'])==('native','mte','A1')
        assert active['dispatch_urma_write'] is True and active['batches']==[32] and active['timer_order']==[0]
        expected='caa02454cdec58cdabfa864d8814f8c10f1ac3beb502a03f5ad6f63db3af8ce6' if spec.get('queued_attempt') else '4a10dd59d1d294451c6fe9fe965a6b4da9037d0910c3f29fbecaa5a8d2ba723f'
        assert active['worker_sha256']==expected
        if spec.get('queued_attempt'):
            assert active['writer_overlay']=='public-batch-cq-retired'
            assert active['writer_overlay_sha256']=='31863543864f747c79e88488ead5b8be50a3f48d7f7293f04012cf2f766ede6a'
        assert len(active['plan'])==1 and active['plan'][0]['tokens']==32 and active['plan'][0]['policy']=='mte'
    elif config['subject'] in ('native64_6p2', 'tilexr64_6p2_bs64'):
        assert re.fullmatch(re.escape(spec['run_prefix']) + '[0-9a-f]{10}', active['run_id'])
        identity = ('native', 'urma6p2', 'A1') if config['subject'] == 'native64_6p2' else ('tilexr', 'urma6p2', 'B1')
        assert (active['backend'], active['transport'], active['trial']) == identity
        assert active['worker_sha256'] == WORKER_SHA
        if config['subject'] == 'tilexr64_6p2_bs64':
            assert active['batches'] == [64]
            assert len(active['plan']) == 1 and active['plan'][0]['tokens'] == 64 and active['plan'][0]['mode'] == 'full'
            assert active['timer_order'] == [0, 1]
    else:
        assert active['run_id'] == spec['run_id']
        assert active['backend'] == 'tilexr' and active['transport'] == 'urma6'
    if config['subject']=='e384_combine_diag2':
        assert active['worker_sha256']=='85fde9c3ac330938c3fafa18fd9c48f5d89e3113998555b83e07dd0b3485e9e8'
        assert active['batches']==[32] and active['timer_order']==[0,1] and active['mode']=='combine'
    if config['subject']=='e384_combine_diag3':
        assert active['worker_sha256']=='76c18f3972b25c52f3e96af0dffa9572fc0b9956694a473c8e3fb5d4a27e7017'
        assert active['batches']==[32] and active['timer_order']==[0,1] and active['mode']=='combine'
    source = (runs / 'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest() == SOURCE_SHA
    resource = literal_assignments(source)['RESOURCE_CODE']
    remote = Path(__file__).with_name('inspect_failed_window_remote.py').read_text(encoding='utf-8')
    common=None
    if config['subject'] in ('e384_combine_diag2','e384_combine_diag3'):
        extra=Path(__file__).with_name('e384_timeout_excerpt.py').read_text(encoding='utf-8')
        if config['subject']=='e384_combine_diag3':
            from run_queued64_full import BASE_SHA
            import ast
            base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
            assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
            payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
            common=payload['common']
            extra+='\n'+Path(__file__).with_name('e384_overlay_provenance_excerpt.py').read_text(encoding='utf-8')
        marker='    print(json.dumps(r), flush=True)';assert remote.count(marker)==1
        remote=remote.replace(marker,'    '+extra.replace('\n','\n    ')+'\n'+marker)
    compile(remote, 'failed-window-remote', 'exec')
    snapshot = runs / 'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'
    sys.path.insert(0, str(snapshot))
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    direct_ssh.PORTS.update({host: 22 for host in hosts})
    with direct_ssh.DirectSSH(output / 'read-only-logs', HELPER) as ssh:
        def query(item):
            node, host = item
            values = dict(RUN_ID=active['run_id'], HOST=host, NODE=node, TARGET_MASTER=hosts[0], RESOURCE_CODE=resource)
            if common is not None:values['COMMON_CODE']=common
            prelude = ''.join(key + '=' + repr(value) + '\n' for key, value in values.items())
            return ssh.run(host, remote_script(remote, prelude), 'failure-' + str(node), timeout=75)
        with concurrent.futures.ThreadPoolExecutor(max_workers=spec['count']) as pool:
            nodes = list(pool.map(query, enumerate(hosts)))
    assert all(n.get('status') == 'queried' for n in nodes), 'diagnostic query unavailable; no workload rerun'
    report = dict(status='PASS', purpose='bounded read-only failure evidence; not workload PASS',
        subject=config['subject'], npu_workloads_started=False, window_identity={key: active[key] for key in
        ('run_id', 'control', 'backend', 'transport', 'mode', 'trial', 'worker_sha256', 'candidate',
         'batches', 'timer_order', 'bootstrap_port', 'window_seconds', 'deadline_epoch','writer_overlay','writer_overlay_sha256','num_experts','model_variant','sdk_commit') if key in active}, nodes=nodes)
    if spec.get('queued_attempt'):
        report['queue_state']=state
        p=execution/'previous-admission-proof.json'
        previous=json.loads(p.read_text(encoding='utf-8'))
        report['previous_iteration3_no_launch_verified']=previous.get('no_release_verified') is True and previous.get('npu_workloads_started') is False
    # Host可能在创建本地result之前失败，保留控制器已经保存的有限错误摘要。
    for name in ('nodes.json', 'nodes-with-records.json'):
        p = phase / name
        if p.is_file() and p.stat().st_size <= 4 * 1024 * 1024:
            data = json.loads(p.read_text(encoding='utf-8'))
            rows = data.get('nodes', []) if isinstance(data, dict) else data
            report[name] = [{key: row[key] for key in ('host', 'node', 'status', 'stage', 'reason',
                'exit_code', 'cleanup_confirmed') if key in row} for row in rows[:8]]
    (output / 'failed-window-evidence.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    exported=export_summary(report)
    if config['subject'] in ('e384_combine_diag2','e384_combine_diag3'):
        for selected,complete in zip(exported['nodes'],nodes):
            selected['worker_boundary_excerpt']=complete.get('worker_boundary_excerpt',[])
            selected['diagnostic_file_inventory']=complete.get('diagnostic_file_inventory',[])
            if 'container_overlay_provenance' in complete:selected['container_overlay_provenance']=complete['container_overlay_provenance']
            for case in selected['cases']:case.pop('model_identity_192_verified',None)
    if config['subject']=='e192_full_mte_a1':
        for selected,complete in zip(exported['nodes'],nodes):
            selected['failure_traceback_tail']=complete.get('log_scan',{}).get('traceback_frames',[])[-8:]
    assert len(json.dumps(exported).encode())<55000
    print(json.dumps(exported), flush=True)


if __name__ == '__main__':
    main()
