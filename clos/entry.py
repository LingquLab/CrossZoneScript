"""通过绿区 TileXR tssh 入口执行本会话的有界部署和验证，保留完整本地证据。"""

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', required=True, help='Bridge 提供的显式参数 JSON')
    options = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert options['host'] == '90.90.93.188'
    assert options['phase'] in {'inspect', 'build', 'run', 'diagnose', 'baseline-inspect', 'mpi-prepare', 'mpi-options', 'qualify', 'qualification-evidence', 'environment-error', 'complete', 'saved'}
    assert re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', options['run_id'])
    repo = Path('D:/cross_zone/TileXR')
    assert (repo / 'tools/tssh/tssh.cmd').is_file()
    roots = [Path.cwd(), *Path.cwd().parents, Path.home() / '.ssh', Path.home()]
    key = next((root / 'npass_id_rsa' for root in roots if (root / 'npass_id_rsa').is_file()), None)
    assert key is not None, 'npass_id_rsa_not_found'
    evidence = Path.cwd() / options['run_id']
    evidence.mkdir(exist_ok=False)
    (evidence / 'request.json').write_text(json.dumps(options), encoding='utf-8')
    inventory = {'version': 1, 'clusters': {'clos': {'user': 'root', 'hosts': [
        {'name': 'clos-target', 'address': options['host']}]}}}
    (evidence / 'hosts.json').write_text(json.dumps(inventory), encoding='utf-8')
    ssh = shutil.which('ssh')
    assert ssh and not any(c in str(key) + ssh for c in ['"', '%', '\n', '\r'])
    (evidence / 'ssh.cmd').write_text(
        '@echo off\n"' + ssh + '" -i "' + str(key) + '" -o IdentitiesOnly=yes -o ForwardAgent=no %*\n',
        encoding='utf-8')
    source = Path(__file__).parent
    if options['phase'] == 'build':
        from package_source import make_archive
        archive, metadata = make_archive(repo, options['revision'], evidence)
        options.update(metadata)
        remote = (source / 'build_remote.py').read_text(encoding='utf-8')
        remote = remote.replace('ARCHIVE_BASE64 = ""', 'ARCHIVE_BASE64 = ' + repr(base64.b64encode(archive).decode('ascii')))
    elif options['phase'] == 'run':
        remote = (source / 'run_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'diagnose':
        remote = (source / 'diagnose_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'baseline-inspect':
        remote = (source / 'baseline_inspect_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'mpi-prepare':
        remote = (source / 'mpi_prepare_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'mpi-options':
        remote = (source / 'mpi_options_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'qualify':
        remote = (source / 'qualify_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'qualification-evidence':
        remote = (source / 'qualification_evidence_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'environment-error':
        remote = (source / 'environment_error_remote.py').read_text(encoding='utf-8')
    elif options['phase'] == 'complete':
        remote = (source / 'complete_remote.py').read_text(encoding='utf-8')
        files = {name: base64.b64encode((source / name).read_bytes()).decode('ascii')
                 for name in ['p2p_kernel.cpp', 'p2p_worker.cpp', 'run_remote.py']}
        remote = remote.replace('FILES_BASE64 = {}', 'FILES_BASE64 = ' + repr(files))
    elif options['phase'] == 'saved':
        remote = (source / 'saved_remote.py').read_text(encoding='utf-8')
    else:
        remote = None
    payload = base64.urlsafe_b64encode(json.dumps(options).encode()).decode('ascii')
    if remote is None:
        script = (source / 'inspect.sh').read_text(encoding='utf-8')
    else:
        script = "set -eo pipefail\npython3 - \"$1\" <<'CZ_CLOS_PY'\n" + remote + '\nCZ_CLOS_PY\n'
    seconds = {'inspect': 100, 'build': 900, 'run': 900, 'diagnose': 120, 'baseline-inspect': 100, 'mpi-prepare': 300, 'mpi-options': 20, 'qualify': 240, 'qualification-evidence': 30, 'environment-error': 60, 'complete': 1200, 'saved': 30}[options['phase']]
    argv = [os.environ.get('COMSPEC', r'C:\Windows\System32\cmd.exe'), '/d', '/c',
            str(repo / 'tools/tssh/tssh.cmd'), '-c', str(evidence / 'hosts.json'), '-C', 'clos',
            '--ssh', str(evidence / 'ssh.cmd'), '--connect-timeout', '10', '--timeout', str(seconds + 35),
            '-I', '--', 'timeout', '--signal=TERM', '--kill-after=15s', str(seconds) + 's',
            'bash', '-s', '--', payload]
    result = subprocess.run(argv, input=script.encode('utf-8'), capture_output=True, timeout=seconds + 60)
    (evidence / 'stdout.log').write_bytes(result.stdout)
    (evidence / 'stderr.log').write_bytes(result.stderr)
    print(json.dumps({'phase': options['phase'], 'tssh_exit': result.returncode,
                      'evidence_directory': str(evidence)}, ensure_ascii=False))
    output = result.stdout.decode('utf-8', errors='replace')
    if remote is None:
        print(output[:45000])
    else:
        records = [line for line in output.splitlines() if 'CZ_CLOS_RESULT ' in line]
        for line in records:
            print(line[line.index('CZ_CLOS_RESULT '):])
        assert records, 'remote_result_missing_check_saved_evidence'
    if result.returncode:
        print('tssh_diagnostic=' + result.stderr.decode('utf-8', errors='replace')[-1500:])
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()
