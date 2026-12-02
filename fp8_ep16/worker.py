#!/usr/bin/env python3
"""Prepare task-local HT builds and run eight owned ranks in the foreground."""
import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import shutil
import socket
import subprocess
import tarfile
import time


def write(path, value):
    Path(path).write_text(json.dumps(value, indent=2) + '\n')


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def occupancy():
    def device(d):
        try:
            p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(d)],
                               capture_output=True, text=True, timeout=12)
            if p.returncode:
                return 'UNKNOWN'
            if 'Process id:' in p.stdout:
                return 'BUSY'
            return 'IDLE' if 'No process in device' in p.stdout else 'UNKNOWN'
        except (OSError, subprocess.TimeoutExpired):
            return 'UNKNOWN'
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        states = list(pool.map(device, range(8)))
    return dict(devices=states, all_idle=states == ['IDLE'] * 8)


def accessible_directory(path):
    try:
        return path.is_dir() and os.access(path, os.R_OK | os.X_OK)
    except OSError:
        return False


def environment(base):
    # Source CANN in a child shell and retain its environment only locally.
    candidates = [Path('/usr/local/Ascend/cann-9.2.2/set_env.sh'),
                  Path('/usr/local/Ascend/ascend-toolkit/set_env.sh'),
                  Path('/usr/local/Ascend/ascend-toolkit/latest/set_env.sh')]
    setup = next((p for p in candidates if p.is_file()), None)
    command = ('source ' + shlex.quote(str(setup)) + ' >/dev/null 2>&1; ') if setup else ''
    p = subprocess.run(['bash', '-c', command + 'env -0'], capture_output=True, check=True, timeout=30)
    inherited = dict(item.split('=', 1) for item in p.stdout.decode().split('\0') if '=' in item)
    allowed = {'PATH', 'LD_LIBRARY_PATH', 'ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME',
               'ASCEND_OPP_PATH', 'ASCEND_AICPU_PATH', 'TOOLCHAIN_HOME', 'TBE_IMPL_PATH',
               'PYTHONPATH', 'LANG', 'LC_ALL', 'HOME', 'USER', 'LOGNAME',
               'TILEXR_UDMA_ROOTINFO_PATH', 'TILEXR_PROFILING_CYCLES_PER_US',
               'TILEXR_PROFILING_CLOCK_BASIS'}
    env = {key: value for key, value in inherited.items() if key in allowed}
    if not env.get('ASCEND_HOME_PATH'):
        for p in ('/usr/local/Ascend/cann-9.2.2', '/usr/local/Ascend/ascend-toolkit/latest'):
            if Path(p).is_dir():
                env['ASCEND_HOME_PATH'] = p
                break
    cann = Path(env['ASCEND_HOME_PATH'])
    driver = Path('/usr/local/Ascend/driver')
    shim = base / 'driver-shim'
    if not accessible_directory(driver / 'kernel/inc'):
        include = cann / 'aarch64-linux/include/driver'
        if accessible_directory(include):
            (shim / 'kernel').mkdir(parents=True, exist_ok=True)
            (shim / 'lib64').mkdir(exist_ok=True)
            for dest, src in ((shim / 'kernel/inc', include),
                              (shim / 'lib64/driver', driver / 'lib64/driver'),
                              (shim / 'lib64/common', driver / 'lib64/common')):
                if src.exists() and not os.path.lexists(dest):
                    dest.symlink_to(src, target_is_directory=True)
            env['ASCEND_DRIVER_PATH'] = str(shim)
    env['LD_LIBRARY_PATH'] = ':'.join([str(driver / 'lib64/driver'), str(driver / 'lib64/common'),
                                     str(cann / 'aarch64-linux/lib64'), env.get('LD_LIBRARY_PATH', '')])
    env['ASCEND_GLOBAL_LOG_LEVEL'] = '3'
    env['ASCEND_PROCESS_LOG_PATH'] = str(base / 'plog')
    return env


def filter_eids(value):
    if isinstance(value, list):
        return [filter_eids(item) for item in value if not (
            isinstance(item, dict) and 'addr' in item and
            not re.fullmatch('[0-9a-fA-F]{32}', str(item['addr'])))]
    if isinstance(value, dict):
        return {key: filter_eids(item) for key, item in value.items()}
    return value


def ensure_source(source, archive):
    """Reuse an extracted candidate only after comparing it with its pinned archive."""
    if not source.exists():
        source.mkdir()
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if not (source / member.name).resolve().is_relative_to(source.resolve()):
                    raise RuntimeError('archive path escape')
            tf.extractall(source)
        return
    with tarfile.open(archive) as tf:
        expected = set()
        for member in tf.getmembers():
            path = source / member.name
            if member.isdir():
                continue
            expected.add(member.name.replace('\\', '/'))
            if member.issym():
                if not path.is_symlink() or os.readlink(path) != member.linkname:
                    raise RuntimeError('extracted source symlink differs from pinned archive')
            elif member.isfile():
                if not path.is_file() or path.is_symlink() or path.stat().st_size != member.size:
                    raise RuntimeError('extracted source differs from pinned archive')
                h = hashlib.sha256()
                with tf.extractfile(member) as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        h.update(block)
                if digest(path) != h.hexdigest():
                    raise RuntimeError('extracted source checksum differs from pinned archive')
            else:
                raise RuntimeError('unsupported archive member')
        actual = {path.relative_to(source).as_posix() for path in source.rglob('*')
                  if path.is_file() or path.is_symlink()}
        if actual != expected:
            raise RuntimeError('extracted source has missing or additional files')


def prepare(base, cfg):
    base.mkdir(parents=True, exist_ok=True)
    env = environment(base)
    root = Path(env.get('TILEXR_UDMA_ROOTINFO_PATH') or '/etc/hccl_rootinfo.json')
    if not root.is_file():
        raise RuntimeError('RootInfo missing: ' + str(root))
    # The task copy excludes IPv4 entries; the shared system file is untouched.
    write(base / 'rootinfo-eid.json', filter_eids(json.loads(root.read_text())))
    env['TILEXR_UDMA_ROOTINFO_PATH'] = str(base / 'rootinfo-eid.json')
    write(base / 'runtime-env.json', env)
    manifest = dict(hostname=socket.gethostname(), rootinfo_source=str(root),
                    rootinfo_sha256=digest(base / 'rootinfo-eid.json'), builds={})
    manifest['cann_root'] = env['ASCEND_HOME_PATH']
    version_file = Path('/usr/local/Ascend/driver/version.info')
    manifest['driver_version'] = next((line.split('=', 1)[1] for line in version_file.read_text().splitlines()
                                       if line.startswith('Version=')), 'unknown') if version_file.is_file() else 'unknown'
    device_info = subprocess.run(['npu-smi', 'info', '-l'], capture_output=True, text=True, timeout=15, check=True)
    write(base / 'device-list.json', dict(stdout=device_info.stdout))
    for variant in ('multi', 'single'):
        source = base / ('source-' + variant)
        archive = base / (variant + '.tar.gz')
        if digest(archive) != cfg['archives'][variant]['sha256']:
            raise RuntimeError('source archive checksum mismatch')
        ensure_source(source, archive)
        build, install = base / ('build-' + variant), base / ('install-' + variant)
        commands = [
            ['cmake', '-S', str(source), '-B', str(build), '-DCMAKE_BUILD_TYPE=Release',
             '-DCMAKE_INSTALL_PREFIX=' + str(install), '-DCMAKE_INSTALL_LIBDIR=lib',
             '-DTILEXR_BUILD_UNITEST=OFF', '-DTILEXR_BUILD_RDMA=OFF',
             '-DTILEXR_BUILD_COMBINE_HT=ON', '-DTILEXR_ENABLE_PROFILING=ON',
             '-DTILEXR_COMBINE_HT_SIM_SEND=OFF', '-DTILEXR_COMBINE_HT_SST_FP32=OFF',
             '-DBUILD_TESTING=ON'],
            ['cmake', '--build', str(build), '--target', 'tilexr_combine_ht_test',
             'tilexr_combine_ht_prefill_contract', 'tilexr_ht_return_flow_contract',
             'tilexr_ht_prefill_contract', 'test_tilexr_data_as_flag_header_compile', '-j', '8'],
            # The single branch's derived aggregate fixture requires C++17.
            # Compile this Host-only contract separately, without changing candidate sources.
            ['c++', '-std=c++17', '-O2', '-I' + str(source / 'include'),
             '-I' + str(source / 'src/ep/combine_ht'),
             str(source / 'tests/ep/ht_send_visit_order.cpp'),
             '-o', str(build / 'ht-send-visit-order-cxx17')],
            [str(build / 'ht-send-visit-order-cxx17')],
            [env.get('CXX', 'c++'), '-std=c++17', '-I' + str(source / 'include'),
             '-I' + str(source / 'src/ep/combine_ht'),
             str(source / 'tests/ep/ht_send_visit_order.cpp'), '-o', str(build / 'ht_send_visit_order_cxx17')],
            [str(build / 'ht_send_visit_order_cxx17')],
            ['ctest', '--test-dir', str(build), '--output-on-failure', '-R',
             'tilexr_(combine_ht_contract|combine_ht_prefill_contract|ht_return_flow_contract|ht_prefill_contract)$'],
            ['cmake', '--install', str(build)],
        ]
        log_path = base / ('build-' + variant + '.log')
        if log_path.exists():
            shutil.copy2(log_path, log_path.with_name(log_path.name + '.' + time.strftime('%Y%m%d-%H%M%S')))
        with log_path.open('wb') as log:
            for command in commands:
                log.write((shlex.join(command) + '\n').encode()); log.flush()
                subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT,
                               check=True, timeout=1800)
        binary = install / 'bin/tilexr_combine_ht_test'
        if not binary.is_file():
            raise RuntimeError('installed test binary missing')
        manifest['builds'][variant] = dict(revision=cfg['revisions'][variant],
                                          binary_sha256=digest(binary), commands=commands)
    ips = subprocess.run(['hostname', '-I'], capture_output=True, text=True, check=True, timeout=10).stdout.split()
    manifest['ipv4'] = [ip for ip in ips if re.fullmatch(r'\d+\.\d+\.\d+\.\d+', ip)]
    manifest['clock_cycles_per_us'] = env.get('TILEXR_PROFILING_CYCLES_PER_US')
    manifest['clock_basis'] = env.get('TILEXR_PROFILING_CLOCK_BASIS')
    write(base / 'prepared.json', manifest)
    print('RESULT_JSON=' + json.dumps(dict(status='PREPARED', **manifest)), flush=True)


def validate(base, cfg):
    manifest = json.loads((base / 'prepared.json').read_text())
    if manifest != {key: value for key, value in cfg['expected'].items() if key != 'status'}:
        raise RuntimeError('prepared manifest differs from saved controller evidence')
    if manifest['hostname'] != socket.gethostname():
        raise RuntimeError('host identity changed')
    prior_runs = {path.name for path in (base / 'runs').glob('*')}
    old_smoke = cfg.get('old_smoke')
    finished_runs = cfg.get('finished_runs', [old_smoke] if old_smoke else [])
    if finished_runs:
        if prior_runs != set(finished_runs):
            raise RuntimeError('unexpected NPU run directories')
        for name in finished_runs:
            receipt = json.loads((base / 'runs' / name / 'receipt.json').read_text())
            exits = receipt.get('exit_codes', [])
            if (receipt.get('status') != 'EXITED' or receipt.get('config', {}).get('run_id') != name or
                    len(exits) != 8 or any(type(code) is not int for code in exits) or (old_smoke and not any(exits))):
                raise RuntimeError('prior run does not have the expected eight confirmed exits')
    elif prior_runs:
        raise RuntimeError('NPU run directory already exists')
    if digest(base / 'routes.u8') != cfg['routes_sha256']:
        raise RuntimeError('saved routes changed')
    if digest(base / 'rootinfo-eid.json') != manifest['rootinfo_sha256']:
        raise RuntimeError('saved RootInfo changed')
    rootinfo = json.loads(Path(manifest['rootinfo_source']).read_text())
    if not isinstance(rootinfo, dict) or not rootinfo:
        raise RuntimeError('current host RootInfo is empty or invalid')
    for variant in ('multi', 'single'):
        archive = base / (variant + '.tar.gz')
        binary = base / ('install-' + variant) / 'bin/tilexr_combine_ht_test'
        if (manifest['builds'][variant]['revision'] != cfg['revisions'][variant] or
                digest(binary) != manifest['builds'][variant]['binary_sha256'] or
                digest(archive) != cfg['archives'][variant]['sha256']):
            raise RuntimeError('prepared candidate identity changed')
        ensure_source(base / ('source-' + variant), archive)
    print('RESULT_JSON=' + json.dumps(dict(status='PREPARED', **manifest)), flush=True)


def prepare_stage_diagnostic(base, cfg):
    expected = cfg['expected']
    manifest = json.loads((base / 'prepared.json').read_text())
    if manifest != {key: value for key, value in expected.items() if key != 'status'}:
        raise RuntimeError('prepared manifest differs from saved evidence')
    if manifest['hostname'] != socket.gethostname() or digest(base / 'routes.u8') != cfg['routes_sha256']:
        raise RuntimeError('host identity or saved routes changed')
    for run_id in cfg['prior_smokes']:
        receipt = json.loads((base / 'runs' / run_id / 'receipt.json').read_text())
        if receipt.get('status') != 'EXITED' or len(receipt.get('exit_codes', [])) != 8:
            raise RuntimeError('prior smoke termination could not be established')
    archive = base / 'multi.tar.gz'
    if digest(archive) != cfg['archive_sha256']:
        raise RuntimeError('diagnostic source archive checksum mismatch')
    if cfg.get('udma_demo'):
        prepare_udma_demo(base, reuse=cfg.get('reuse_udma_demo', False))
        return
    diagnostic = base / 'stage-diagnostic'
    build = diagnostic / 'build'
    env = json.loads((base / 'runtime-env.json').read_text())
    if cfg.get('reuse_install'):
        verify_stage_diagnostic(diagnostic, env)
        return
    if cfg.get('install_existing'):
        install_stage_diagnostic(diagnostic, build, env)
        return
    diagnostic.mkdir()
    source = diagnostic / 'source'
    ensure_source(source, archive)
    fixture = source / 'tests/moonep_combine_ht/pipeline_integration.h'
    original = fixture.read_text()
    anchor = '            if (!localOnly && !finalOnly) {\n                checkStatuses(fenceStatus, 1, kFinalReduceStatusStride);'
    if original.count(anchor) != 1:
        raise RuntimeError('unexpected pipeline fixture version')
    diagnostic_code = '''            if (complete) {
                const auto dumpStatus = [&](const char *stage, DeviceBuffer &buffer) {
                    std::vector<uint32_t> values(buffer.bytes / sizeof(uint32_t));
                    buffer.Download(values.data());
                    std::cerr << "STAGE_STATUS " << stage << ' ' << values.size();
                    for (const uint32_t value : values) std::cerr << ' ' << value;
                    std::cerr << std::endl;
                };
                dumpStatus("fence", fenceStatus);
                dumpStatus("local", localStatus);
                dumpStatus("return", returnStatus);
                dumpStatus("inter", sendStatus);
                dumpStatus("final", finalStatus);
            }
'''
    fixture.write_text(original.replace(anchor, diagnostic_code + anchor))
    original_config = manifest['builds']['multi']['commands'][0]
    configure = list(original_config)
    configure[configure.index('-S') + 1] = str(source)
    configure[configure.index('-B') + 1] = str(build)
    with (diagnostic / 'build.log').open('wb') as log:
        for command in (configure, ['cmake', '--build', str(build), '--target', 'tilexr_combine_ht_test', '-j', '8']):
            subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1800)
    install_stage_diagnostic(diagnostic, build, env)


def install_stage_diagnostic(diagnostic, build, env):
    install = diagnostic / 'install'
    with (diagnostic / 'install.log').open('wb') as log:
        for command in (['cmake', '--build', str(build), '--target', 'test_tilexr_data_as_flag_header_compile', '-j', '4'],
                        ['cmake', '--install', str(build), '--prefix', str(install)]):
            subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)
    verify_stage_diagnostic(diagnostic, env)


def verify_stage_diagnostic(diagnostic, env):
    install = diagnostic / 'install'
    lib = install / 'lib'
    binary = install / 'bin/tilexr_combine_ht_test'
    kernel_dir = lib / 'tilexr/kernels'
    for name in ('tilexr_moonep_combine_ht_kernel.o', 'tilexr_ep_ht_local_return_kernel.o',
                 'tilexr_ep_ht_inter_server_send_kernel.o', 'tilexr_ep_ht_final_reduce_kernel.o'):
        if not (kernel_dir / name).is_file():
            raise RuntimeError('diagnostic kernel missing from install: ' + name)
    runtime = dict(env, LD_LIBRARY_PATH=str(lib) + ':' + env.get('LD_LIBRARY_PATH', ''))
    dependencies = subprocess.check_output(['ldd', str(binary)], env=runtime, text=True, timeout=15)
    (diagnostic / 'ldd.log').write_text(dependencies)
    if 'not found' in dependencies:
        raise RuntimeError('diagnostic runtime has unresolved dependencies')
    tilexr_libraries = {}
    for line in dependencies.splitlines():
        match = re.match(r'\s*(libtile(?:xr|-comm)[^\s]*)\s+=>\s+(.+)\s+\(0x[\da-fA-F]+\)\s*$', line)
        if match:
            tilexr_libraries[match[1]] = Path(match[2]).resolve(strict=True)
    if ('libtilexr-moonep-combine-ht-pipeline.so' not in tilexr_libraries or
            any(path != (lib / name).resolve(strict=True) for name, path in tilexr_libraries.items())):
        raise RuntimeError('diagnostic runtime dependencies do not resolve to the installed prefix')
    print('RESULT_JSON=' + json.dumps(dict(status='DIAGNOSTIC_READY', sha256=digest(binary))), flush=True)


def prepare_udma_demo(base, reuse=False):
    source = base / 'source-multi'
    ensure_source(source, base / 'multi.tar.gz')
    build = base / 'native-udma-demo'
    lib = base / 'install-multi/lib'
    env = json.loads((base / 'runtime-env.json').read_text())
    configure = ['cmake', '-S', str(source / 'tests/udma'), '-B', str(build),
                 '-DBUILD_TILEXR_UDMA_DEMO=ON', '-DTILEXR_LIB=' + str(lib / 'libtile-comm.so')]
    if not reuse:
        build.mkdir()
        with (build / 'build.log').open('wb') as log:
            for command in (configure, ['cmake', '--build', str(build), '--target', 'tilexr_udma_demo', '-j', '4']):
                subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)
    binary = build / 'tilexr_udma_demo'
    runtime = dict(env, LD_LIBRARY_PATH=f'{build}:{lib}:' + env.get('LD_LIBRARY_PATH', ''))
    dependencies = subprocess.check_output(['ldd', str(binary)], env=runtime, text=True, timeout=15)
    (build / 'ldd.log').write_text(dependencies)
    if 'not found' in dependencies or not (build / 'libtilexr_udma_demo_kernel.so').is_file():
        raise RuntimeError('native UDMA demo dependencies are incomplete')
    print('RESULT_JSON=' + json.dumps(dict(status='DIAGNOSTIC_READY', sha256=digest(binary))), flush=True)


def stop_owned(children):
    for p in children:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 10
    while any(p.poll() is None for p in children) and time.monotonic() < deadline:
        time.sleep(.2)
    for p in children:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    for p in children:
        p.wait(timeout=10)


def run_case(base, cfg):
    env = json.loads((base / 'runtime-env.json').read_text())
    case = cfg['case']
    directory = base / 'runs' / cfg['run_id']
    directory.mkdir(parents=True, exist_ok=False)
    lock = (base / 'ep16-device.lock').open('a+')
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    state = occupancy()
    write(directory / 'occupancy-before.json', state)
    if not state['all_idle']:
        print('RESULT_JSON=' + json.dumps(dict(status='NOT_STARTED_BUSY', **state)))
        return
    if cfg['rank_start'] == 0:
        ip, port = cfg['comm_id'].rsplit(':', 1)
        with socket.socket() as bootstrap:
            bootstrap.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            bootstrap.bind((ip, int(port) + cfg['domain']))
            bootstrap.listen(1)
    # Host networking can change while the controller waits for idle devices.
    manifest = json.loads((base / 'prepared.json').read_text())
    rootinfo = json.loads(Path(manifest['rootinfo_source']).read_text())
    if not isinstance(rootinfo, dict) or not rootinfo:
        raise RuntimeError('current host RootInfo is empty or invalid')
    run_rootinfo = directory / 'rootinfo-eid.json'
    write(run_rootinfo, filter_eids(rootinfo))
    env['TILEXR_UDMA_ROOTINFO_PATH'] = str(run_rootinfo)
    write(directory / 'rootinfo-provenance.json', dict(source=manifest['rootinfo_source'],
          build_time_sha256=manifest['rootinfo_sha256'], run_sha256=digest(run_rootinfo)))
    env.update(TILEXR_COMM_ID=cfg['comm_id'], TILEXR_ENABLE_UDMA='1',
               TILEXR_UDMA_SHARED_QP_COUNT='24', TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16')
    install = base / ('install-' + case['variant'])
    diagnostic_sha = cfg.get('diagnostic_sha256')
    udma_demo = cfg.get('udma_demo')
    if diagnostic_sha and not udma_demo:
        install = base / 'stage-diagnostic/install'
    binary = install / 'bin/tilexr_combine_ht_test'
    library_path = str(install / 'lib')
    if udma_demo:
        binary = base / 'native-udma-demo/tilexr_udma_demo'
        library_path = str(binary.parent) + ':' + library_path
        qp_count, six_port_count = cfg.get('demo_qps', (24, 16))
        if (qp_count, six_port_count) not in ((24, 16), (2, 1)):
            raise ValueError('unsupported diagnostic QP configuration')
        env.update(TILEXR_UDMA_SHARED_QP_COUNT=str(qp_count), TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=str(six_port_count),
                   TILEXR_DEMO_EXPECT_QP_COUNT=str(qp_count), TILEXR_DEMO_SHARED_QP_DOMAIN=str(cfg['domain']),
                   TILEXR_DEMO_EXPECT_UDMA='1', TILEXR_DEMO_REREGISTER='0')
    if diagnostic_sha and digest(binary) != diagnostic_sha:
        raise RuntimeError('diagnostic binary identity changed')
    env['LD_LIBRARY_PATH'] = library_path + ':' + env.get('LD_LIBRARY_PATH', '')
    children, logs = [], []
    deadline = time.monotonic() + cfg['case_timeout']
    try:
        for device in range(8):
            rank = cfg['rank_start'] + device
            rank_dir = directory / ('rank-' + str(rank))
            rank_dir.mkdir()
            command = [str(binary), '--mode', 'pipeline',
                       '--world', '16', '--rank', str(rank), '--device', str(device),
                       '--domain', str(cfg['domain']), '--tokens', '8192', '--hidden', '7168',
                       '--topk', '6', '--experts', '256', '--routes', str(base / 'routes.u8'),
                       '--iterations', str(cfg['iterations']), '--intra-cores', '4', '--inter-cores', '4',
                       '--reducers', '32', '--peer-slots', '2', '--port0-jetties', '2',
                       '--port1-jetties', '1', '--batch-rounds', '1', '--visit-policy', '0',
                       '--rotate-start-by-chunk', '0', '--wait', '0', '--splits', '1',
                       '--chunk', str(case['chunk']), '--final-blocks', str(case['final_blocks']),
                       '--final-reduce-pipeline', str(case['dedicated'])]
            if cfg['profile']:
                command += ['--profile', str(rank_dir / 'capture')]
            if udma_demo:
                command = [str(binary), '16', str(rank), '1', '16', '8', '0']
            write(rank_dir / 'meta.json', dict(command=command, rank=rank, device=device,
                                              revision=cfg['revision'], hostname=socket.gethostname()))
            log = (rank_dir / 'stdout.log').open('wb'); logs.append(log)
            children.append(subprocess.Popen(command, env=env, stdout=log,
                                             stderr=subprocess.STDOUT, start_new_session=True))
        write(directory / 'receipt.json', dict(status='RUNNING', pids=[p.pid for p in children], config=cfg))
        while any(p.poll() is None for p in children):
            if not diagnostic_sha and any(p.poll() not in (None, 0) for p in children):
                raise RuntimeError('rank failure; inspect task-local rank logs')
            if time.monotonic() > deadline:
                raise TimeoutError('case deadline')
            time.sleep(.5)
        if not diagnostic_sha and any(p.returncode for p in children):
            raise RuntimeError('rank exit failure')
    finally:
        stop_owned(children)
        for log in logs:
            log.close()
        write(directory / 'receipt.json', dict(status='EXITED', exit_codes=[p.returncode for p in children], config=cfg))
        lock.close()
    if diagnostic_sha:
        ranks = []
        for device, child in enumerate(children):
            rank = cfg['rank_start'] + device
            lines = (directory / ('rank-' + str(rank)) / 'stdout.log').read_text(errors='replace').splitlines()
            if udma_demo:
                hits = [line[:460] for line in lines if re.search(r'debug words|qpCount=|UDMARegister |ERROR|MISMATCH|failed', line)
                        and not re.search(r'(?i)token|password|secret|credential|https?://', line)]
                ranks.append(dict(rank=rank, exit_code=child.returncode,
                                  correct=any('TileXR UDMA demo success' in line for line in lines),
                                  evidence=hits[:5]))
                continue
            stages = {}
            for line in lines:
                if line.startswith('STAGE_STATUS '):
                    _, stage, count, *words = line.split()
                    if len(words) != int(count):
                        raise RuntimeError('truncated diagnostic stage status')
                    nonzero = [(i, int(word)) for i, word in enumerate(words) if int(word) != 0]
                    stages[stage] = dict(nonzero_count=len(nonzero), first=nonzero[:16])
            ranks.append(dict(rank=rank, exit_code=child.returncode, stages=stages,
                              correct=any('correctness=pass' in line for line in lines),
                              error=next((line[:350] for line in reversed(lines)
                                          if not stages and re.search(r'(?i)error|fail|not found|timeout|invalid', line)
                                          and not re.search(r'(?i)token|password|secret|credential|https?://', line)), None)))
        print('RESULT_JSON=' + json.dumps(dict(status='DIAGNOSTIC_COMPLETE', ranks=ranks)), flush=True)
        return
    print('RESULT_JSON=' + json.dumps(dict(status='COMPLETE', run_id=cfg['run_id'], ranks=8)), flush=True)


def pack(base, cfg):
    run = base / 'runs' / cfg['run_id']
    archive = base / (cfg['run_id'] + '.tar.gz')
    with tarfile.open(archive, 'w:gz', compresslevel=1) as tf:
        for path in sorted(run.rglob('*')):
            if not path.is_file():
                continue
            if path.name == 'rootinfo-eid.json':
                continue
            if path.suffix == '.records':
                if cfg.get('selected_iteration') is None or not path.name.endswith(
                        '.round' + str(cfg['selected_iteration']) + '.records'):
                    continue
            tf.add(path, arcname=str(Path(run.name) / path.relative_to(run)))
    print('RESULT_JSON=' + json.dumps(dict(path=str(archive), sha256=digest(archive), bytes=archive.stat().st_size)))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'validate', 'prepare-stage-diagnostic', 'occupancy', 'run', 'pack'])
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--config', type=Path)
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text()) if args.config else {}
    if args.action == 'occupancy':
        print('RESULT_JSON=' + json.dumps(occupancy()))
    else:
        {'prepare': prepare, 'validate': validate, 'prepare-stage-diagnostic': prepare_stage_diagnostic,
         'run': run_case, 'pack': pack}[args.action](args.base, cfg)


if __name__ == '__main__':
    main()
