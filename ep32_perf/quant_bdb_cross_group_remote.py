"""Qualify host81's selected cross-group pair once, then run the pinned experiment."""
import csv
import ctypes
import hashlib
import io
import json
import math
import os
import pathlib
import re
import shlex
import subprocess

SHA = 'bdbaf8ceaf494dc6e30fa3211bc0968985a013ee'
BUILD = pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1')
GATES = pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
SMOOTH_SHA = '1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'


def main():
    root = BUILD / 'cross-group-run-v1'
    root.mkdir(exist_ok=False)
    receipt = root / 'result.json'
    state = {'status': 'PREPARING', 'host': '90.90.93.81', 'sha': SHA, 'cann_version': '9.3.0',
             'devices': [0, 4], 'groups': {}, 'synthetic_smooth_sha256': SMOOTH_SHA,
             'experiment_launched': False, 'device_reset': False}

    def save():
        receipt.write_text(json.dumps(state, indent=2))

    def occupancy(label):
        config = root / 'env_list.json'
        config.write_text(json.dumps({'version': 1, 'defaults': {'devices': [0, 4],
            'probe_timeout_seconds': 15}, 'environments': [{'name': 'host81-cross-group', 'ssh': 'local'}]}))
        p = subprocess.run(['/usr/bin/python3', str(GATES / 'check_npu_status.py'), str(config)],
                           capture_output=True, text=True, timeout=45)
        (root / (label + '.occupancy.json')).write_text(p.stdout)
        if p.returncode != 0:
            raise RuntimeError(label + ': selected devices busy or indeterminate; checker exit ' + str(p.returncode))
        assert json.loads(p.stdout)['safe_to_use'] is True

    native = ('set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\n'
              'unset ASCEND_RT_VISIBLE_DEVICES\n')
    try:
        build = json.loads((BUILD / 'build-result.json').read_text())
        assert build['status'] == 'BUILD_PASS' and build['sha'] == SHA
        for item in build['artifacts']:
            assert hashlib.sha256(pathlib.Path(item['path']).read_bytes()).hexdigest() == item['sha256']
        smooth = GATES / 'smooth.fp32'
        assert hashlib.sha256(smooth.read_bytes()).hexdigest() == SMOOTH_SHA
        state['smooth_metadata'] = json.loads((GATES / 'smooth.metadata.json').read_text())
        checker = GATES / 'check_npu_status.py'
        assert hashlib.sha256(checker.read_bytes()).hexdigest() == '7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
        # Read the entire retained matrix rather than the earlier bounded excerpt.
        lines = (GATES / 'topology-npu0.stdout').read_text().splitlines()
        labels = lines[0].split()
        npu_labels = [name for name in labels if re.fullmatch(r'NPU\d+', name)]
        graph = {int(name[3:]): set() for name in npu_labels}
        for line in lines[1:]:
            fields = line.split()
            if not fields or fields[0] not in npu_labels:
                continue
            source = int(fields[0][3:])
            assert len(fields) >= len(npu_labels) + 1
            for name, link in zip(npu_labels, fields[1:]):
                if link.startswith('UB&'):
                    target = int(name[3:])
                    graph[source].add(target)
                    graph[target].add(source)
        remaining = set(graph)
        groups = []
        while remaining:
            todo = [min(remaining)]
            group = set()
            while todo:
                node = todo.pop()
                if node in group:
                    continue
                group.add(node)
                todo.extend(graph[node] - group)
            remaining -= group
            groups.append(sorted(group))
        groups.sort(key=lambda x: x[0])
        assert len(groups) == 4, 'Four topology groups were not confirmed'
        group0 = next(i for i, g in enumerate(groups) if 0 in g)
        group4 = next(i for i, g in enumerate(groups) if 4 in g)
        assert group0 != group4, 'Selected devices are not from different topology groups'
        state['groups'] = {'visible_groups': groups, 'sender_group_index': group0,
                           'receiver_group_index': group4, 'unavailable_device11_excluded': 11 not in graph}
        occupancy('pre-peer')
        state['stage'] = 'peer-capability'
        save()
        os.environ.pop('ASCEND_RT_VISIBLE_DEVICES', None)
        acl = ctypes.CDLL('/usr/local/Ascend/cann-9.3.0/lib64/libascendcl.so')
        acl.aclInit.argtypes = [ctypes.c_char_p]
        acl.aclrtCreateContext.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int]
        acl.aclrtDestroyContext.argtypes = [ctypes.c_void_p]
        acl.aclrtDeviceCanAccessPeer.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int]
        contexts = []
        initialized = False
        try:
            rc = acl.aclInit(None)
            assert rc == 0, 'aclInit returned ' + str(rc)
            initialized = True
            for device in [0, 4]:
                ctx = ctypes.c_void_p()
                rc = acl.aclrtCreateContext(ctypes.byref(ctx), device)
                assert rc == 0, 'aclrtCreateContext returned ' + str(rc)
                contexts.append(ctx)
            state['peer_access'] = []
            for sender, receiver in [(0, 4), (4, 0)]:
                capable = ctypes.c_int()
                rc = acl.aclrtDeviceCanAccessPeer(ctypes.byref(capable), sender, receiver)
                state['peer_access'].append({'sender': sender, 'receiver': receiver,
                                             'rc': rc, 'capable': capable.value})
        finally:
            state['peer_context_cleanup'] = [acl.aclrtDestroyContext(ctx) for ctx in reversed(contexts)]
            if initialized:
                state['peer_finalize_rc'] = acl.aclFinalize()
        assert all(x == 0 for x in state['peer_context_cleanup']) and state['peer_finalize_rc'] == 0
        if not all(x['rc'] == 0 and x['capable'] == 1 for x in state['peer_access']):
            state['status'] = 'BLOCKED_CROSS_GROUP_PEER_UNSUPPORTED'
            save()
            print(json.dumps(state))
            return
        state['firmware'] = []
        for device in [0, 4]:
            p = subprocess.run(['npu-smi', 'info', '-t', 'board', '-i', str(device)],
                               capture_output=True, text=True, timeout=10)
            assert p.returncode == 0, 'Firmware identity query failed'
            state['firmware'].append({'device': device, 'versions': [line.strip() for line in
                p.stdout.splitlines() if 'Software Version' in line or 'Firmware Version' in line]})

        # This new device subset has a distinct qualification identity. Never
        # repeat the previous 0/1 run or relabel it as covering the cross-group path.
        qualification = GATES / 'hccl-qualification-host81-dev0-4-aiv-only.json'
        if qualification.exists():
            qual = json.loads(qualification.read_text())
            assert qual.get('qualification_verified') is True, 'Existing cross-group qualification is not verified; do not repeat'
        else:
            occupancy('pre-hccl')
            binary = pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/hccl_test/bin/all_reduce_test')
            assert hashlib.sha256(binary.read_bytes()).hexdigest() == 'd331d16c67e8526879ca5c46c8629dbaece6e76949c6dedbe3a17459cee60017'
            argv = ['timeout', '--kill-after=10s', '180s', '/usr/local/mpich-4.1.3/bin/mpirun', '-n', '2',
                    str(binary), '-b', '8K', '-e', '1M', '-f', '2', '-d', 'fp32', '-o', 'sum',
                    '-p', '2', '-a', 'aiv_only', '-c', '1']
            qual = {'status': 'CLAIMED_ONCE', 'host': '90.90.93.81', 'devices': [0, 4],
                    'cann_version': '9.3.0', 'accelerator': 'aiv_only', 'mpi_root': '/usr/local/mpich-4.1.3',
                    'firmware': state['firmware'], 'topology_groups': state['groups'],
                    'hccl_binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
                    'command': shlex.join(argv), 'qualification_verified': False}
            with qualification.open('x') as f:
                json.dump(qual, f, indent=2)
            state['stage'] = 'cross-group-hccl-once'
            save()
            prefix = native + ('export PATH=/usr/local/mpich-4.1.3/bin:$PATH\n'
                'export LD_LIBRARY_PATH=/usr/local/mpich-4.1.3/lib:/usr/local/mpich-4.1.3/lib64:${LD_LIBRARY_PATH:-}\n'
                'export ASCEND_RT_VISIBLE_DEVICES=0,4\n')
            with (root / 'hccl.log').open('wb') as log:
                p = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', prefix + 'exec ' + shlex.join(argv)],
                                   cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=210)
            text = (root / 'hccl.log').read_text(errors='replace')
            checks = re.findall(r'^\s*(\d+)\s*\|[^\n]*\|\s*(success|failed|fail)\s*$', text, re.M | re.I)
            expected = {8192 * (2 ** i) for i in range(8)}
            verified = p.returncode == 0 and {int(x[0]) for x in checks} == expected and all(x[1].lower() == 'success' for x in checks)
            qual.update(status='COMPLETED', exit_code=p.returncode, check_results=checks,
                        qualification_verified=verified, log=str(root / 'hccl.log'))
            qualification.write_text(json.dumps(qual, indent=2))
            state['hccl_qualification'] = qual
            if not verified:
                state.update(status='STOPPED_BASELINE_UNHEALTHY', first_error=[line[:260] for line in text.splitlines()[-8:]])
                save()
                print(json.dumps(state))
                return
        state['hccl_qualification'] = qual
        occupancy('pre-experiment')
        binary = BUILD / 'source/build-quant-ablation/src/ep/tilexr_quant_mte_ablation'
        kernel = binary.with_name('tilexr_ep_quant_mte_ablation.o')
        argv = ['timeout', '--kill-after=10s', '180s', str(binary), str(kernel), str(smooth), '0', '4']
        state.update(stage='quant-mte-eight-cases', experiment_launched=True, command=shlex.join(argv),
                     warmups_per_case=5, samples_per_case=20)
        save()
        with (root / 'experiment.stdout').open('wb') as out, (root / 'experiment.stderr').open('wb') as err:
            p = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', native + 'exec ' + shlex.join(argv)],
                               cwd=root, stdout=out, stderr=err, timeout=210)
        state['experiment_exit'] = p.returncode
        stdout = (root / 'experiment.stdout').read_text(errors='replace')
        stderr = (root / 'experiment.stderr').read_text(errors='replace')
        csv_lines = [line for line in stdout.splitlines() if line.startswith(('mode,', 'mxfp8,', 'int8,'))]
        rows = list(csv.DictReader(io.StringIO('\n'.join(csv_lines))))
        expected = {(mode, n) for mode in ['mxfp8', 'int8'] for n in [16, 32, 64, 128]}
        seen = {(r['mode'], int(r['tokens'])) for r in rows}
        valid = p.returncode == 0 and len(rows) == 8 and seen == expected
        if valid:
            for row in rows:
                values = [float(row[name]) for name in ['median_us', 'min_us', 'max_us']]
                valid = valid and all(math.isfinite(x) and x > 0 for x in values)
                valid = valid and values[1] <= values[0] <= values[2]
                valid = valid and int(row['wire_bytes']) == int(row['tokens']) * 8192
        state['csv'] = csv_lines
        state['host_receive_assertions_passed'] = valid
        state['status'] = 'PASS' if valid else 'EXPERIMENT_FAILED'
        if not valid:
            error_lines = [line for line in (stderr + '\n' + stdout).splitlines()
                           if re.search(r'error|fail|mismatch|exception|timeout', line, re.I)]
            state['first_error'] = [line[:260] for line in (error_lines or stderr.splitlines() or stdout.splitlines())[:6]]
        assert hashlib.sha256(smooth.read_bytes()).hexdigest() == SMOOTH_SHA
        try:
            occupancy('post-experiment')
            state['post_occupancy_exit'] = 0
        except RuntimeError as exc:
            state['post_occupancy_error'] = str(exc)
    except Exception as exc:
        state.update(status='STOPPED', error=type(exc).__name__ + ': ' + str(exc)[:220])
    save()
    print(json.dumps(state))


if __name__ == '__main__':
    main()
