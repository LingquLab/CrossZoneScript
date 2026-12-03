"""Survey independent SHMEM QP creation on same-numbered cards, sequentially.

Keep the existing whole-host admission and pidfd cleanup guards. A failed card
may be followed by another card only after both owned process trees are cleaned.
"""
import concurrent.futures
import contextlib
import json
import pathlib
import runpy
import subprocess
import sys
import uuid

from pidfd_compat import patch_guard

HERE = pathlib.Path(__file__).resolve().parent
HOSTS = ['90.90.93.188', '90.90.93.79']


def arguments():
    arg_file = HERE.parent.parent / 'args.json'
    if arg_file.is_file():
        return json.loads(arg_file.read_text())
    return json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}


def source_for(device, status_file, backend='shmem'):
    source = (HERE / 'run_newpair_tilexr_link.py').read_text()
    changes = {
        "guard=(HERE/'guard_finish_on_foreign.py').read_text()":
            "guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())",
        "agent_python='/usr/bin/python3'": "agent_python='/root/ep8flow/bin/python'",
        'newpair-tilexr-link-status.json': str(status_file),
        "'TILEXR_RDMA_DEVICE':'hrn5_0'": "'TILEXR_RDMA_DEVICE':'hrn5_" + str(device // 2) + "'",
        "build+'/install/lib:/root/deepep-validation-6473-newpair-v1/comm/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'":
            "'/root/deepep-validation-6473-newpair-v1/source/third-party/shmem/install/shmem/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'",
        "[build+'/bench-build/bench',str(rank),'0','512','512','2','0',build+'/bench-build/bench_kernel.o','--run','1']":
            "['/root/deepep-validation-6473-newpair-v1/shmem-link-probe-v1/probe',str(rank),'" + str(device) + "']",
        "s.get('completed')==512": "s.get('completed')==2",
        # Do not wait or launch when another user is occupying any guarded card.
        'time.monotonic()+3600': 'time.monotonic()',
    }
    if backend == 'tilexr':
        changes.pop("s.get('completed')==512")
        executable = "[build+'/bench-build/bench',str(rank),'0','512','512','2','0',build+'/bench-build/bench_kernel.o','--run','1']"
        changes[executable] = executable.replace("str(rank),'0'", "str(rank),'" + str(device) + "'")
        library = "build+'/install/lib:/root/deepep-validation-6473-newpair-v1/comm/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'"
        changes[library] = "build+'/install/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'"
    for old, new in changes.items():
        assert old in source, old
        source = source.replace(old, new)
    return source


ERROR_READER = r'''
import pathlib,json,re
root=pathlib.Path(ROOT)
launcher=root/'guard-active-once/launcher.log'
out={'host':HOST,'diagnostics':[]}
if launcher.is_file():
    lines=launcher.read_text(errors='replace').splitlines()
    out['diagnostics']=[s[:260] for s in lines if 'SHMEM_PROBE' in s or re.search(r'RDMA.*failed|MATCHED_FAIL',s)][-4:]
    anchor=launcher.stat().st_mtime
    p=pathlib.Path('/root/ascend/log/debug/plog')
    files=sorted((f for f in p.glob('plog*.log') if abs(f.stat().st_mtime-anchor)<180),key=lambda f:f.stat().st_mtime,reverse=True)[:10]
    errors=[]
    for f in files:
        with f.open('rb') as stream:
            stream.seek(max(0,f.stat().st_size-1048576))
            text=stream.read(1048576).decode(errors='replace')
        for line in text.splitlines():
            if not re.search(r',(?:probe|bench)\)',line): continue
            if re.search(r'DlHalResAddrMapV2|RsNdaCreateQpExtend|Res map failed|Res addr map fail',line):
                errors.append(line[:300])
    out['vendor_errors']=errors[:3]
print(json.dumps(out))
'''


def main(options=None):
    options = arguments() if options is None else options
    devices = options.get('devices', list(range(16)))
    backend = options.get('backend', 'shmem')
    assert backend in ['shmem', 'tilexr']
    assert devices and len(devices) <= 16
    assert len(set(devices)) == len(devices)
    assert all(type(d) is int and 0 <= d < 16 for d in devices)
    run_id = uuid.uuid4().hex[:12]
    receipt = pathlib.Path(backend + '-card-survey-' + run_id + '.json')
    state = {'survey_status': 'RUNNING', 'devices': devices, 'rows': [],
             'test': 'independent_SHMEM_ROCE_init_finalize' if backend == 'shmem' else 'TileXR_AIV_RDMA_bidirectional_correctness',
             'tilexr_library_used': backend == 'tilexr'}
    receipt.write_text(json.dumps(state, indent=2))
    shared = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    helper = runpy.run_path(str(shared / 'productfa10-performance-driver.py'))
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
                               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10']

    def errors(host, root):
        code = 'ROOT=' + repr(root) + '\nHOST=' + repr(host) + '\n' + ERROR_READER
        p = subprocess.run(pre + ['root@' + host, 'python3 -'], input=code,
                           capture_output=True, text=True, timeout=40)
        assert p.returncode == 0, 'Saved error retrieval failed: ' + host
        return json.loads(p.stdout)

    for device in devices:
        sf = pathlib.Path('shmem-card-survey-' + run_id + '-dev' + str(device) + '-status.json')
        ns = {'__name__': 'shmem_survey_case', '__file__': str(HERE / 'run_newpair_tilexr_link.py'),
              'patch_guard': patch_guard}
        exec(compile(source_for(device, sf, backend), 'guarded-survey-case.py', 'exec'), ns)
        failure = None
        with pathlib.Path(str(sf) + '.controller.log').open('x', encoding='utf-8') as log:
            try:
                with contextlib.redirect_stdout(log):
                    ns['main']()
            except AssertionError as exc:
                failure = str(exc)
        case = json.loads(sf.read_text())
        result = case.get('result')
        if not result:
            state['rows'].append({'device': device, 'status': 'NOT_TESTED', 'reason': failure})
            state['survey_status'] = 'STOPPED_UNAVAILABLE'
            receipt.write_text(json.dumps(state, indent=2))
            break
        guards = [g for host in result['hosts'] for g in host['evidence']['guards']]
        if result.get('execution_status') == 'NOT_LAUNCHED_WAIT':
            state['rows'].append({'device': device, 'status': 'NOT_TESTED', 'reason': result.get('reason')})
            state['survey_status'] = 'STOPPED_UNAVAILABLE'
            receipt.write_text(json.dumps(state, indent=2))
            break
        assert len(guards) == 2 and all(g.get('cleanup_confirmed') is True for g in guards), 'Cleanup unconfirmed; stop survey'
        assert not any(g.get('runtime_contended') for g in guards), 'Contended case; stop survey'
        reasons = [g.get('reason') or '' for g in guards]
        unavailable = any('foreign_device_process' in reason or
                          'device_process_identity_unverifiable' in reason or
                          'runtime_resources_lost' in reason for reason in reasons)
        row = {'device': device, 'status': 'INTERRUPTED_UNAVAILABLE' if unavailable else result['status'],
               'root': result['root'], 'execution_status': result.get('execution_status'),
               'reason': result.get('reason'), 'guards': guards}
        if result['status'] != 'PASS':
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                row['failure_evidence'] = list(pool.map(lambda h: errors(h, result['root']), HOSTS))
        state['rows'].append(row)
        receipt.write_text(json.dumps(state, indent=2))
        if unavailable:
            state['survey_status'] = 'STOPPED_UNAVAILABLE'
            break
    else:
        state['survey_status'] = 'COMPLETED'
    receipt.write_text(json.dumps(state, indent=2))
    compact = []
    for row in state['rows']:
        item = {'device': row['device'], 'status': row['status']}
        if row['status'] != 'PASS':
            item['evidence_saved'] = bool(row.get('failure_evidence'))
            item['reason'] = row.get('reason') or 'Initialization/finalization test failed; inspect saved evidence'
        compact.append(item)
    print(json.dumps({'survey_status': state['survey_status'], 'receipt': str(receipt),
                      'hosts': HOSTS, 'rows': compact, 'tilexr_library_used': backend == 'tilexr'}))
    state['receipt'] = str(receipt)
    return state


if __name__ == '__main__':
    main()
