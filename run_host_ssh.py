"""Run the pinned MegaMoE launcher using Docker exec over the Pod's host SSH."""
import concurrent.futures
import contextlib
import hashlib
import io
import json
import logging
import lzma
import re
import shlex
import ssl
import struct
import sys
import tarfile
import urllib.request
import warnings
from pathlib import Path

STAGE = '/var/tmp/megamoe_v43_bundle_d6ecda16'
RPM_BASE = 'https://repo.openeuler.org/openEuler-24.03-LTS-SP4/OS/aarch64/Packages/'
RPM_SUFFIX = '-0.190-11.oe2403sp4.aarch64.rpm'
RPM_HASHES = {
    'elfutils-devel': '026afb5edbbbac858729f4d3d53ac45463693f041907540ffb738eacaa6b5b09',
    'elfutils-libelf-devel': '620c6148453e341e47351c077a51644a6d17c6c396d002a38d550aa34d8d6f0b',
}

HOST_SCRIPT = r'''
import concurrent.futures
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from types import SimpleNamespace

variant, revision, timer, attempt, master, *peers = sys.argv[1:]
hosts = [master, *peers]
repo = Path('/workspace/megamoe_sentinel_v43_ab_d6ecda16') / variant
root = Path(__file__).parent
output_parent = root / 'results' / attempt
output_parent.mkdir(parents=True, exist_ok=False)
env_file = '/opt/deepgemm-ep64/etc/worker-env.sh'
python_bin = '/usr/local/python3.12.16/bin/python3'


def host_command(host, argv):
    if host == master:
        return argv
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
            'root@' + host, shlex.join(argv)]


def container_command(host, argv):
    return host_command(host, ['docker', 'exec', '-i', 'deepep_test', *argv])


def shell(host, command, *, local):
    return container_command(master if local else host, ['bash', '-c', command])


def check_occupancy(host):
    check = """
for d in 0 1 2 3 4 5 6 7; do
    if ! status=$(LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$d" 2>/dev/null); then
        echo unknown
    elif grep -qi 'Process id' <<< "$status"; then
        echo busy
    elif grep -Fq 'No process in device.' <<< "$status"; then
        echo idle
    else
        echo unknown
    fi
done
"""
    try:
        status = subprocess.run(host_command(host, ['bash', '-c', check]),
                                capture_output=True, text=True, timeout=65)
    except subprocess.TimeoutExpired:
        return {'idle': 0, 'busy': 0, 'unknown': 8, 'error': 'timeout'}
    states = [line for line in status.stdout.splitlines() if line in ('idle', 'busy', 'unknown')]
    if status.returncode or len(states) != 8:
        return {'idle': 0, 'busy': 0, 'unknown': 8, 'rc': status.returncode}
    return {state: states.count(state) for state in ('idle', 'busy', 'unknown')}


def run():
    deps = repo.parent / 'elfutils-0.190-11' / attempt
    dep_path = shlex.quote(str(deps))
    subprocess.run(container_command(master, ['mkdir', '-p', str(deps)]), check=True, timeout=20)
    with (root / (attempt + '-headers.tar')).open('rb') as headers:
        subprocess.run(container_command(master, ['tar', '-xf', '-', '-C', str(deps)]),
                       stdin=headers, check=True, timeout=30)
    for header in ('elfutils/libdwfl.h', 'elfutils/libdw.h', 'libelf.h', 'gelf.h'):
        subprocess.run(container_command(master, ['test', '-f', str(deps / 'usr/include' / header)]),
                       check=True, timeout=15)

    source = output_parent / 'launcher'
    (source / 'scripts').mkdir(parents=True)
    (source / 'tests').mkdir()
    for name in ('scripts/run_megamoe_ep64.py', 'tests/ep64-clock-align.default'):
        subprocess.run(['docker', 'cp', f'deepep_test:{repo / name}', str(source / name)],
                       check=True, timeout=30)
    spec = importlib.util.spec_from_file_location('launcher', source / 'scripts/run_megamoe_ep64.py')
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    def prepare(args, output):
        cache = repo / '.megamoe-runs/code'
        package = shlex.join(['timeout', '-k', '10', '540', 'bash',
                              str(repo / 'scripts/package_megamoe_run.sh'),
                              str(repo), revision, python_bin, str(cache)])
        command = (f'test "$(git -C {shlex.quote(str(repo))} rev-parse HEAD)" = {revision} && '
                   f'source {env_file} && export CPATH={dep_path}/usr/include${{CPATH:+:$CPATH}} && {package}')
        log_path = output / 'package.log'
        with log_path.open('w') as log:
            subprocess.run(shell(master, command, local=True), stdout=log,
                           stderr=subprocess.STDOUT, check=True, timeout=580)
        snapshot = Path(log_path.read_text().splitlines()[-1])
        if snapshot.parent != cache or not re.fullmatch(revision + '-[0-9a-f]{64}', snapshot.name):
            raise RuntimeError('Unexpected snapshot path')
        archive = output / 'snapshot.tar.gz'
        subprocess.run(['docker', 'cp', f'deepep_test:{snapshot}.tar.gz', str(archive)],
                       check=True, timeout=90)
        path = shlex.quote(str(snapshot))
        parent = shlex.quote(str(snapshot.parent))

        def sync(item):
            rank, host = item
            if rank:
                install = (f'set -eu; if test -d {path}; then exit; fi; mkdir -p {parent}; '
                           f'tmp=$(mktemp -d {parent}/.receive.XXXXXXXX); '
                           """trap 'rm -rf -- "$tmp"' EXIT; tar -xzf - -C "$tmp"; """
                           f'mv -T "$tmp" {path} || test -d {path}')
                with archive.open('rb') as stream:
                    subprocess.run(shell(host, install, local=False), stdin=stream,
                                   check=True, timeout=120)
            check = ('import pathlib,deep_gemm; '
                     'assert pathlib.Path(deep_gemm._C.__file__).resolve().parent == '
                     'pathlib.Path.cwd() / "deep_gemm"')
            command = (f'source {env_file} && cd {path} && '
                       'export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" && '
                       + shlex.join(['timeout', '60', python_bin, '-c', check]))
            with (output / f'node{rank:02d}_import.log').open('w') as log:
                subprocess.run(shell(host, command, local=rank == 0), stdout=log,
                               stderr=subprocess.STDOUT, check=True, timeout=80)
            return host, 'source' if rank == 0 else 'verified'

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            synced = dict(pool.map(sync, enumerate(hosts)))
        (output / 'code_sync.json').write_text(json.dumps(
            {'commit': revision, 'snapshot': snapshot.name, 'nodes': synced}, indent=2) + '\n')
        archive.unlink()
        return snapshot

    def copy_results(host, source_path, destination):
        target = Path(destination)
        if target.exists():
            raise FileExistsError(target)
        source_path = Path(source_path)
        command = container_command(host, ['tar', '-C', str(source_path.parent), '-cf', '-', source_path.name])
        with subprocess.Popen(command, stdout=subprocess.PIPE) as producer:
            with producer.stdout:
                process = subprocess.run(['tar', '-C', str(target.parent), '-xf', '-'],
                                         stdin=producer.stdout, timeout=180)
            if process.returncode or producer.wait(timeout=10):
                raise RuntimeError(f'Result transfer failed for {host}')
        if not target.is_dir():
            raise RuntimeError(f'Missing result directory for {host}')

    def launcher_run(argv, **kwargs):
        if argv[0] == 'scp':
            host, source_path = argv[-2].split(':', 1)
            return copy_results(host, source_path, argv[-1])
        return subprocess.run(argv, **kwargs)

    original_launch = launcher.launch

    def launch(args, output, code):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            occupancy = list(pool.map(check_occupancy, hosts))
        (output / 'prelaunch_occupancy.json').write_text(json.dumps(occupancy) + '\n')
        if any(node['idle'] != 8 for node in occupancy):
            raise RuntimeError('EP64 occupancy check failed')
        original_launch(args, output, code)
        copy_results(master, output / 'node00', output / 'node00')

    launcher.subprocess = SimpleNamespace(
        Popen=subprocess.Popen, STDOUT=subprocess.STDOUT, TimeoutExpired=subprocess.TimeoutExpired,
        run=launcher_run)
    launcher.shell = shell
    launcher.prepare_code = prepare
    launcher.launch = launch
    os.environ.pop('MEGAMOE_EP64_RESTRICTED_SSH', None)
    os.chdir(output_parent)
    sys.argv = [
        str(source / 'scripts/run_megamoe_ep64.py'), '--hosts', *hosts, '--repo', str(repo),
        '--env-file', env_file, '--python', python_bin, '--timer', timer,
        '--LL', '1', '--bs', '32', '64', '128', '256', '512', '1024',
        '--combine-policy', 'auto', '--routing', 'balanced', '--clock-align', '1',
        '--clock-align-lead-us', '200000', '--port', '28361', '--timeout', '900',
    ]
    launcher.main()


run()
'''


def read_inventory(inventory):
    raw = Path(inventory).read_bytes()
    try:
        content = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        content = raw.decode('gb18030')
    section = ''
    hosts = []
    password = None
    for line in map(str.strip, content.splitlines()):
        if '【' in line:
            section = line
            continue
        if 'POD' not in section.upper():
            continue
        node = re.fullmatch(r'((?:\d{1,3}\.){3}\d{1,3})(?::8)?', line)
        if node:
            hosts.append(node[1])
        credential = re.fullmatch(r'(?:密码|口令|password|passwd|pwd)\s*[:：=]?\s+(\S+)', line, re.I)
        if credential:
            password = credential[1]
    if len(set(hosts)) != 8 or len(hosts) != 8 or not password:
        raise ValueError('Pod inventory mismatch')
    return hosts, password


def load_paramiko():
    try:
        import paramiko
    except ImportError:
        for path in Path.cwd().parent.glob('*/urma-bench/ssh-deps'):
            sys.path.insert(0, str(path))
            try:
                import paramiko
                break
            except ImportError:
                continue
        else:
            raise
    return paramiko


def rpm_headers(data):
    def skip_header(offset):
        if data[offset:offset + 4] != b'\x8e\xad\xe8\x01':
            raise ValueError('Invalid RPM header')
        entries, size = struct.unpack_from('>II', data, offset + 8)
        return offset + 16 + 16 * entries + size

    payload_offset = skip_header((skip_header(96) + 7) & ~7)
    archive = lzma.decompress(data[payload_offset:])
    offset = 0
    while archive[offset:offset + 6] == b'070701':
        header = archive[offset:offset + 110]
        mode = int(header[14:22], 16)
        size = int(header[54:62], 16)
        namesize = int(header[94:102], 16)
        start = offset + 110
        name = archive[start:start + namesize - 1].decode('utf-8').removeprefix('./')
        if name == 'TRAILER!!!':
            return
        start = (start + namesize + 3) & ~3
        offset = (start + size + 3) & ~3
        if mode & 0o170000 == 0o100000 and re.fullmatch(r'usr/include/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+\.h', name):
            yield name, archive[start:start + size]
    raise ValueError('Unexpected RPM payload format')


def stage_dependencies(sftp, attempt):
    tls = ssl._create_unverified_context()
    headers = {}
    for package, expected in RPM_HASHES.items():
        name = package + RPM_SUFFIX
        with urllib.request.urlopen(RPM_BASE + name, context=tls, timeout=30) as response:
            data = response.read(1024 * 1024 + 1)
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('Unexpected openEuler development package digest')
        headers.update(rpm_headers(data))
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode='w') as archive:
        for name, content in sorted(headers.items()):
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    with sftp.open(f'{STAGE}/{attempt}-headers.tar', 'wb') as stream:
        stream.write(payload.getvalue())


def main(options):
    variant, timer, attempt = (options[key] for key in ('variant', 'timer', 'attempt'))
    if timer not in (0, 1) or not re.fullmatch(r'(?:base|v43)-timer[01]-hostssh[0-9]+', attempt):
        raise ValueError('Invalid task arguments')
    revision = {
        'base': 'c69b0dae5f113b6dceb33c0649cac13241c26c5d',
        'v43': '40b091d165048c8371470d46bd0a39f97a0d5d97',
    }[variant]
    hosts, password = read_inventory(options['inventory'])
    if hosts != options['hosts']:
        raise ValueError('Pod host order changed')
    paramiko = load_paramiko()
    with paramiko.SSHClient() as client:
        client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(hosts[0], username='root', password=password, look_for_keys=False,
                       allow_agent=False, timeout=8, banner_timeout=10, auth_timeout=15)
        remote = f'{STAGE}/{attempt}.py'
        log = f'{STAGE}/{attempt}.log'
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            stage_dependencies(sftp, attempt)
            with sftp.open(remote, 'xw') as stream:
                stream.write(HOST_SCRIPT.encode('utf-8'))
        launch = shlex.join(['timeout', '-k', '30', '1700', 'python3', remote,
                             variant, revision, str(timer), attempt, options['master'], *hosts[1:]])
        command = f'{launch} > {shlex.quote(log)} 2>&1'
        stdin, out, err = client.exec_command(command, timeout=1750)
        stdin.close()
        out.read()
        err.read()
        rc = out.channel.recv_exit_status()

        probe = r"""
import csv, json, pathlib, re, sys
directory, log, timer = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), int(sys.argv[3])
report = {'controller_tail': log.read_text(errors='replace').splitlines()[-8:]}
outputs = sorted(directory.glob('megamoe_ep64_timer*'))
if outputs:
    out = outputs[-1]
    report['run_path'] = str(out)
    sync = out / 'code_sync.json'
    if sync.is_file():
        report['code_commit'] = json.loads(sync.read_text())['commit']
    occupancy = out / 'prelaunch_occupancy.json'
    if occupancy.is_file():
        report['prelaunch_occupancy'] = json.loads(occupancy.read_text())
    package_log = out / 'package.log'
    if package_log.is_file() and not sync.is_file():
        with package_log.open(errors='replace') as stream:
            errors = [line.strip()[:300] for line in stream if re.search(
                r'fatal error|error:|undefined reference|cannot find|no such file', line, re.I)]
        report['package_errors'] = errors[:4]
    files = list(out.glob('node*/case*/rank*_msprof.csv'))
    report['rank_sample_count'] = len(files)
    report['rank_timer_json_count'] = len(list(out.glob('node*/case*/rank*_timer.json')))
    perf = out / 'rank_max_percentiles.csv'
    if perf.is_file():
        report['percentiles'] = list(csv.DictReader(perf.open()))
        maxima = {}
        for f in files:
            case = f.parent.name
            durations = [float(row['duration_us']) for row in csv.DictReader(f.open())]
            maxima[case] = list(map(max, zip(maxima.get(case, durations), durations)))
        report['mean_us'] = {case: sum(durations)/len(durations) for case, durations in maxima.items()}
    report['node_errors'] = {}
    for node in sorted(out.glob('node??.log')):
        with node.open(errors='replace') as stream:
            line = next((s.strip()[:280] for s in stream if re.search(
                r'peer wait timeout|RuntimeError|aicore exception|error code is|fatal', s, re.I)), None)
        if line:
            report['node_errors'][node.name] = line
print(json.dumps(report))
"""
        args = ['python3', '-c', probe, f'{STAGE}/results/{attempt}', log, str(timer)]
        stdin, out, err = client.exec_command(shlex.join(args), timeout=35)
        stdin.close()
        data = out.read(32768).decode('utf-8', 'replace')
        err.read(8192)
        report = json.loads(data) if out.channel.recv_exit_status() == 0 else {}
        print(json.dumps({'variant': variant, 'timer': timer, 'commit': revision, 'rc': rc,
                          'controller_log': log, 'report': report}).replace(password, '[redacted]'))


if __name__ == '__main__':
    warnings.filterwarnings('ignore')
    logging.disable(logging.CRITICAL)
    try:
        if sys.argv[1:2] != ['--args-file']:
            raise ValueError('Missing Bridge argument file')
        with contextlib.redirect_stderr(io.StringIO()):
            main(json.loads(Path(sys.argv[2]).read_text(encoding='utf-8')))
    except Exception as exc:
        print(json.dumps({'stage': 'host_ssh_run', 'error_type': type(exc).__name__}))
