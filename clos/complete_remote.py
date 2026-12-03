"""复用已保存的 HCCL 成功汇总，完成默认路径和三个卡对的强制 CLOS 验证矩阵。"""

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time
import traceback

FILES_BASE64 = {}
SESSION = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe')


def occupancy(device, file):
    check = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, timeout=10)
    file.write_bytes(check.stdout + check.stderr)
    text = check.stdout.decode(errors='replace')
    if check.returncode or not ('No process in device' in text or re.search(r'NPU ID\s*:\s*' + str(device) + r'\b', text)):
        return 'unknown'
    return 'busy' if re.search(r'Process id\s*:', text, re.I) else 'idle'


def wait_idle(devices, root, timeout_seconds=120):
    attempts = timeout_seconds // 5 + 1
    for attempt in range(attempts):
        states = {str(device): occupancy(device, root / ('occupancy-' + str(device) + '.log')) for device in devices}
        if all(state == 'idle' for state in states.values()):
            return states
        if any(state == 'unknown' for state in states.values()):
            raise RuntimeError('device_occupancy_unknown_' + json.dumps(states))
        if attempt < attempts - 1:
            time.sleep(5)
    raise RuntimeError('devices_busy_after_' + str(timeout_seconds) + '_seconds_' + json.dumps(states))


def main(args):
    root = SESSION / args['run_id']
    root.mkdir(exist_ok=False)
    build = SESSION / args['build_run_id']
    built = json.loads((build / 'build-result.json').read_text())
    assert built['status'] == 'PASS' and built['revision'] == args['revision']
    qualification = json.loads((SESSION / 'qualification-1415-connect120-once/result.json').read_text())
    assert qualification['exit_code'] == 0 and qualification['success_rows'] == 1
    assert qualification['post_occupancy'] == {'14': 'idle', '15': 'idle'}
    env = dict(os.environ)
    env.update(json.loads((build / 'run-env.json').read_text()))
    for key in ['ASCEND_RT_VISIBLE_DEVICES', 'ASCEND_VISIBLE_DEVICES']:
        env.pop(key, None)
    env.update(TILEXR_ENABLE_IPC='1', TILEXR_ENABLE_UDMA='0', TILEXR_ENABLE_SDMA='0',
               TILEXR_ENABLE_CCU_BACKEND='0', TILEXR_ENABLE_CREDIT_IPC='0', TILEXR_LOG_LEVEL='INFO')
    for name, content in FILES_BASE64.items():
        (root / name).write_bytes(base64.b64decode(content))
    result = {'status': 'FAIL', 'root': str(root), 'revision': built['revision'], 'core_sha256': built['sha256']['core'],
              'cann': built['cann'], 'arch': built['arch'], 'functional': [], 'p2p': [],
              'baseline': {'saved_global_check': 'success', 'individual_rank_output': 'not printed by official tool',
                           'record': str(SESSION / 'qualification-1415-connect120-once/result.json'),
                           'checker_two_row_requirement': 'not an HCCL failure'},
              'configuration': {'participants': 2, 'peer_per_rank': 1, 'unordered_pairs_per_case': 1,
                  'concurrent_data_directions': 1, 'mode': 'one direction at a time', 'sender_aiv': 32,
                  'receiver_aiv': 0, 'payloads_bytes': [1048576, 67108864], 'input_per_payload': 1,
                  'padding': 0, 'ub_chunk_bytes_per_aiv': 65536, 'mte_repetitions_per_sample': 32,
                  'warmup_samples': 3, 'measured_samples': 7, 'CCU_payload_Loop_MS_bank': 'not applicable: IPC/MTE path',
                  'timing': 'sender steady_clock: Host rtKernelLaunchWithFlagV2 through stream synchronization; excludes Host stage exchange and receiver D2H validation',
                  'validation': 'receiver checks full payload and both 64-byte guards after every sample; does not validate every inner repetition'}}
    def logged(command, name, timeout):
        with (root / (name + '.log')).open('wb') as log:
            executed = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env, timeout=timeout)
        if executed.returncode:
            lines = (root / (name + '.log')).read_text(errors='replace').splitlines()
            errors = [line[:1200] for line in lines if 'error:' in line or 'undefined reference' in line]
            result['diagnostic'] = errors[:7] if errors else lines[-7:]
            raise RuntimeError(name + '_exit_' + str(executed.returncode))
    def functional(pair, force, suffix, elements):
        directory = root / suffix
        directory.mkdir()
        wait_idle(pair, directory, args.get('wait_timeout_seconds', 120))
        request = dict(args, run_id=args['run_id'] + '-' + suffix, devices=pair,
                       cases=[[force, value] for value in elements], base_port=38900 + len(result['functional']) * 200)
        payload = base64.urlsafe_b64encode(json.dumps(request).encode()).decode()
        execution = subprocess.run([sys.executable, str(root / 'run_remote.py'), payload], capture_output=True, timeout=260, env=env)
        (directory / 'runner-stdout.log').write_bytes(execution.stdout)
        (directory / 'runner-stderr.log').write_bytes(execution.stderr)
        record = json.loads((SESSION / request['run_id'] / 'result.json').read_text())
        record['script_exit'] = execution.returncode
        result['functional'].append(record)
        (root / 'matrix-progress.json').write_text(json.dumps(result, indent=2))
        return record
    try:
        cann = Path(built['cann'])
        arch = built['arch']
        compiler = shutil.which('ccec', path=env['PATH']) or shutil.which('bisheng', path=env['PATH'])
        assert compiler, 'device_compiler_missing'
        includes = [cann / (arch + '-linux/include'), cann / (arch + '-linux/include/ascendc'),
                    cann / (arch + '-linux/ascendc/include'), cann / (arch + '-linux/pkg_inc'),
                    cann / (arch + '-linux/pkg_inc/runtime'), cann / (arch + '-linux/tikcpp/tikcfw'),
                    cann / (arch + '-linux/tikcpp/tikcfw/interface'), cann / (arch + '-linux/tikcpp/tikcfw/impl'),
                    cann / 'compiler/tikcpp/tikcfw', cann / 'compiler/tikcpp/tikcfw/interface', cann / 'compiler/tikcpp/tikcfw/impl']
        flags = ['-I' + str(path) for path in includes if path.is_dir()]
        object_file = root / 'p2p_tmp.o'
        kernel = root / 'p2p_kernel.o'
        logged([compiler, '-xcce', '-std=gnu++17', '-O2', '--cce-aicore-only',
                '--cce-aicore-arch=dav-c310-vec', '-mllvm', '-cce-aicore-record-overflow=false',
                *flags, '-c', str(root / 'p2p_kernel.cpp'), '-o', str(object_file)], 'p2p-kernel-compile', 120)
        candidates = [Path(compiler).resolve().parent / 'ld.lld', cann / 'bin/ld.lld',
                      cann / (arch + '-linux/ccec_compiler/bin/ld.lld'), cann / 'tools/bisheng_compiler/bin/ld.lld']
        linker = next((path for path in candidates if path.is_file()), None)
        assert linker, 'CANN_device_linker_missing'
        logged([str(linker), '-m', 'aicorelinux', '-Ttext=0', str(object_file), '--static', '-o', str(kernel),
                '--allow-multiple-definition'], 'p2p-kernel-link', 30)
        with kernel.open('r+b') as stream:
            assert stream.seek(0, 2) < 1048576
            stream.truncate(1048576)
        worker = root / 'p2p_worker'
        host_flags = flags + ['-I' + str(build / 'source/include'),
                             '-I' + str(cann / (arch + '-linux/include/experiment'))]
        logged(['g++', '-std=c++14', '-O2', *host_flags, str(root / 'p2p_worker.cpp'),
                '-L' + str(build / 'source/install/lib'), '-L/usr/local/Ascend/driver/lib64/driver',
                '-L' + str(cann / (arch + '-linux/lib64')), '-ltile-comm', '-lascendcl', '-lruntime',
                '-lascend_hal', '-ldl', '-pthread', '-o', str(worker)], 'p2p-host-build', 90)
        result['p2p_sha256'] = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in
                                [('worker', worker), ('kernel', kernel), ('kernel_source', root / 'p2p_kernel.cpp')]}
        if args.get('compile_only', False):
            result.update(status='PASS', compile_only=True, npu_workloads_started=False)
            result['occupancy_after_compile'] = {str(device): occupancy(device, root / ('compile-occupancy-' + str(device) + '.log')) for device in [7, 11, 14, 15]}
            result['occupying_processes'] = []
            for device in [7, 11, 14, 15]:
                text = (root / ('compile-occupancy-' + str(device) + '.log')).read_text(errors='replace')
                for pid in re.findall(r'Process id\s*:\s*(\d+)', text, re.I):
                    ps = subprocess.run(['ps', '-p', pid, '-o', 'pid=,ppid=,user=,comm=,etime='], capture_output=True, timeout=5)
                    result['occupying_processes'].append({'device': device, 'identity': ps.stdout.decode(errors='replace').strip()})
            (root / 'result.json').write_text(json.dumps(result, indent=2))
            print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
            return 0
        default = functional([14, 15], 0, 'default-1415', [16, 262144])
        assert default['status'] == 'PASS', 'default_AllGather_failed'
        cases = [(0, 0, 1048576), (0, 0, 67108864), (0, 1, 1048576), (0, 1, 67108864), (1, 0, 1048576)]
        for index, (force, sender, payload_bytes) in enumerate(cases):
            directory = root / ('p2p-' + str(index))
            directory.mkdir()
            locks = []
            processes = []
            streams = []
            record = {'force_clos': force, 'source_device': [14, 15][sender], 'destination_device': [14, 15][1-sender],
                      'payload_bytes': payload_bytes, 'root': str(directory)}
            result['p2p'].append(record)
            try:
                for device in [14, 15]:
                    lock = open('/tmp/tilexr-device-' + str(device) + '.lock', 'a+')
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locks.append(lock)
                record['pre_occupancy'] = wait_idle([14, 15], directory, args.get('wait_timeout_seconds', 120))
                env.update(TILEXR_IPC_FORCE_CLOS=str(force), TILEXR_COMM_ID='127.0.0.1:' + str(40300 + index * 100))
                for rank, device in enumerate([14, 15]):
                    stream = (directory / ('rank-' + str(rank) + '.log')).open('wb')
                    streams.append(stream)
                    processes.append(subprocess.Popen([str(worker), str(rank), str(device), str(sender),
                        str(payload_bytes), '32', '32', '3', '7', '61', str(kernel)], env=env,
                        stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True))
                deadline = time.monotonic() + 130
                for process in processes:
                    process.wait(timeout=max(1, deadline - time.monotonic()))
                for stream in streams:
                    stream.close()
                texts = [(directory / ('rank-' + str(rank) + '.log')).read_text(errors='replace') for rank in [0, 1]]
                record['exit_codes'] = [process.returncode for process in processes]
                record['samples'] = []
                record['rank_exits'] = []
                checks = []
                for text in texts:
                    for line in text.splitlines():
                        for prefix, target in [('P2P_SAMPLE ', record['samples']), ('P2P_EXIT ', record['rank_exits']), ('P2P_CHECK ', checks)]:
                            if line.startswith(prefix):
                                target.append(json.loads(line[len(prefix):]))
                record['post_occupancy'] = {str(device): occupancy(device, directory / ('post-' + str(device) + '.log')) for device in [14, 15]}
                assert all(value == 'idle' for value in record['post_occupancy'].values()), 'p2p_post_occupancy_not_idle'
                if force == 1 and all('aclrtIpcMemSetAttr CLOS request failed, ret=207000' in text for text in texts):
                    assert len(record['rank_exits']) == 2 and all(item['cleanup_ok'] for item in record['rank_exits'])
                    assert not record['samples']
                    record.update(status='UNSUPPORTED', first_error='aclrtIpcMemSetAttr=207000', bandwidth='not measurable')
                    break
                assert record['exit_codes'] == [0, 0]
                assert len(record['rank_exits']) == 2 and all(item['cleanup_ok'] for item in record['rank_exits'])
                assert len(checks) == 10 and all(item['payload_and_guards_ok'] for item in checks)
                measured = [sample['gbps'] for sample in record['samples'] if not sample['warmup']]
                assert len(measured) == 7
                record.update(status='PASS', payload_and_guards_ok=True,
                              gbps_median=statistics.median(measured), gbps_min=min(measured), gbps_max=max(measured))
            finally:
                for process in processes:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=65)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait(timeout=5)
                            record['forced_exit_cleanup_unconfirmed'] = True
                for stream in streams:
                    stream.close()
                for lock in reversed(locks):
                    fcntl.flock(lock, fcntl.LOCK_UN)
                    lock.close()
                record['diagnostic'] = []
                if record.get('status') != 'PASS':
                    for path in directory.glob('rank-*.log'):
                        errors = [line[:600] for line in path.read_text(errors='replace').splitlines() if re.search(r'P2P_ERROR|P2P_EXCEPTION|ret=207000|CLEANUP_UNCONFIRMED', line)]
                        record['diagnostic'].append({'rank_log': path.name, 'errors': errors[-5:]})
                (root / 'matrix-progress.json').write_text(json.dumps(result, indent=2))
        for pair, suffix in [([11, 15], 'forced-1115'), ([7, 15], 'forced-0715')]:
            record = functional(pair, 1, suffix, [16])
            unsupported = all('ret=207000' in json.dumps(item) for item in record.get('diagnostic', [])) and len(record.get('diagnostic', [])) == 2
            record['feature_outcome'] = 'UNSUPPORTED' if unsupported else record['status']
        result['requested_matrix_complete'] = True
        result['comparison'] = 'FORCE_CLOS=1 initialization unsupported; no valid bandwidth ratio'
        result['status'] = 'FAIL' if any(item.get('status') != 'PASS' for item in result['p2p']) or any(item['status'] != 'PASS' for item in result['functional']) else 'PASS'
    except Exception as error:
        result.update(error_type=type(error).__name__, reason=str(error)[:1200])
        (root / 'failure.txt').write_text(traceback.format_exc())
    (root / 'result.json').write_text(json.dumps(result, indent=2))
    print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main(json.loads(base64.urlsafe_b64decode(sys.argv[1]))))
