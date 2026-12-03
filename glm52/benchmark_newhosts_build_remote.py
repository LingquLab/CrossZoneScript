"""Build original sources on replacement servers and CPU-check exact and rounded payloads."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import time

WORK = Path('/root/.cache/benchmark-opt-f0e03742/768m7k16p-1')
VARIANT = 'UB_MicroBenchmark-v2-arbitrary-grain-20260916'
PROJECT = WORK / 'source' / VARIANT
SOURCE = PROJECT / 'src/runtime/aiv_urma_test_with_tilexr'
BUILD = WORK / 'build-1'
CANN = Path(task_cann)
assert str(CANN) in ('/usr/local/Ascend/cann-9.2.0', '/usr/local/Ascend/cann-9.1.0')
assert os.getuid() == 0 and hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == task_boot_sha256
archive_path = WORK / 'source.tar.gz'
assert hashlib.sha256(archive_path.read_bytes()).hexdigest() == '0ff73dd002d2aaa77cb918192ac31113fbbaebc1047e6668aa53fc5dbd5b0499'
source_root = WORK / 'source'
source_root.mkdir(mode=0o700, exist_ok=False)
expected = {}
with tarfile.open(archive_path) as archive:
    for member in archive.getmembers():
        if not member.isfile() or not member.name.startswith(VARIANT + '/'):
            continue
        relative = Path(member.name)
        assert not relative.is_absolute() and '..' not in relative.parts
        path = source_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        data = archive.extractfile(member).read()
        path.write_bytes(data)
        expected[member.name] = hashlib.sha256(data).hexdigest()
assert expected
BUILD.mkdir(mode=0o700, exist_ok=False)
state = {'status': 'RUNNING', 'kernel_launch': False, 'node': task_node, 'started_unix': time.time(), 'pid': os.getpid(), 'steps': [], 'source_files': len(expected), 'cann': str(CANN), 'payload_candidates': []}
state_file = WORK / 'build-1.json'

def save():
    state_file.write_text(json.dumps(state))

save()
try:
    driver = WORK / 'driver-shim'
    (driver / 'kernel').mkdir(parents=True)
    (driver / 'lib64').mkdir()
    headers = CANN / 'aarch64-linux/include/driver'
    libraries = Path('/usr/local/Ascend/driver/lib64/driver')
    assert (headers / 'ascend_hal.h').is_file() and (libraries / 'libascend_hal.so').is_file()
    (driver / 'kernel/inc').symlink_to(headers, target_is_directory=True)
    (driver / 'lib64/driver').symlink_to(libraries, target_is_directory=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith('TILEXR_')}
    env.update(BENCH_TASK_DRIVER_PATH=str(driver), TILEXR_SOC_NAME='Ascend950', TILEXR_CANN_VER=CANN.name.removeprefix('cann-'))
    setup = 'source ' + str(CANN) + '/set_env.sh >/dev/null 2>&1\nexport ASCEND_HOME_PATH=' + str(CANN) + '\nexport ASCEND_DRIVER_PATH="$BENCH_TASK_DRIVER_PATH"\nexport LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}\nexec "$@"'
    commands = [
        (['g++', '-O2', '-std=c++17', str(PROJECT / 'tests/arbitrary_grain_test.cpp'), '-o', str(BUILD / 'arbitrary_grain_cpu_test')], 45),
        ([str(BUILD / 'arbitrary_grain_cpu_test')], 20),
        (['g++', '-O2', '-std=c++17', str(PROJECT / 'tests/config_probe.cpp'), str(SOURCE / 'common/config.cpp'), '-I' + str(PROJECT / '3rd/nlohmann_json/single_include'), '-I' + str(SOURCE / 'common'), '-o', str(BUILD / 'config_probe')], 45),
        (['cmake', '-S', str(SOURCE), '-B', str(BUILD), '-DCMAKE_BUILD_TYPE=Release'], 60),
        (['cmake', '--build', str(BUILD), '--parallel', '4'], 180),
    ]
    with (BUILD / 'build.log').open('wb') as log:
        for command, timeout in commands:
            p = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', setup, 'bash', *command], env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
            state['steps'].append({'command': command[:2], 'exit': p.returncode})
            save()
            assert p.returncode == 0, 'Native build or CPU mapping check failed'
    logical = 768 * 1024 * 1024
    peer = logical // 16
    wqe = 7 * 1024
    full, remainder = divmod(peer, wqe)
    for name, count, rank_send in (('exact', full + bool(remainder), peer * 15), ('floor', full, full * wqe * 15), ('ceil', full + 1, (full + 1) * wqe * 15)):
        case = WORK / ('cpu-' + name + '-768m7k')
        case.mkdir(mode=0o700)
        op = json.loads(json.dumps(case_bundle['op']))
        op['data_para'].update(wqe_size=wqe, source_wqe_stride=wqe, destination_wqe_stride=wqe, repeat_num=count, rank_send_bytes=rank_send, wqes_per_slot=1)
        op['micro_arch_para'].update(participant_ranks=list(range(16)), local_rank_size=8, fullmesh_enabled=True, die0_clos_jetty_num=2, die1_clos_jetty_num=4, jetty_num=13, clos_destinations_per_jetty=4, receiver_rotation_wqes=8, rounds_per_launch=1)
        (case / 'op.json').write_text(json.dumps(op))
        cfg = json.loads(json.dumps(case_bundle['config']))
        cfg['comm0']['rank_range'] = [0, 0]
        cfg['comm0']['tilexr_rank'] = task_node * 8
        cfg['process0']['engine0']['comms']['comm0'] = ['op']
        path = case / ('rank-' + str(task_node * 8) + '.json')
        path.write_text(json.dumps(cfg))
        check_env = dict(env)
        check_env.update(TILEXR_WARMUP_ITERATIONS='5', TILEXR_MEASURED_ITERATIONS='50', TILEXR_COMM_DOMAIN='61', TILEXR_UDMA_QP_ROUTE_SPEC=','.join(['port_count:2'] * 2 + ['port_count:6'] * 4))
        probe = subprocess.run([str(BUILD / 'config_probe'), str(path)], env=check_env, capture_output=True, text=True, timeout=10)
        (case / 'probe.stdout').write_text(probe.stdout)
        (case / 'probe.stderr').write_text(probe.stderr)
        state['payload_candidates'].append({'name': name, 'wqe_bytes': wqe, 'repeat_num': count, 'network_bytes_per_rank': rank_send, 'logical_bytes_per_rank': rank_send // 15 * 16, 'probe_exit': probe.returncode, 'probe_diagnostic': probe.stderr[:600]})
    binary = BUILD / 'aiv_urma_tilexr'
    assert binary.is_file()
    state.update(status='PASS', binary=str(binary), binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), cpu_mapping_check_passed=True)
except Exception as error:
    state.update(status='FAIL', error_class=type(error).__name__)
    raise
finally:
    state['sources_unchanged'] = all(hashlib.sha256((source_root / name).read_bytes()).hexdigest() == digest for name, digest in expected.items())
    state['finished_unix'] = time.time()
    save()
assert state['sources_unchanged']
print(json.dumps(state))
