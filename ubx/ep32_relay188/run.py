"""Stage the requested EP32 relay commit on green and run its single-host benchmark."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision = args['revision']
if not re.fullmatch('[0-9a-f]{40}', revision):
    raise ValueError('expected a pinned TileXR commit')
host = args.get('host', '90.90.93.188')
if host not in ('90.90.93.188', '90.90.93.79'):
    raise ValueError('unexpected relay test host')
batches = args.get('batches', [32])
if not batches or any(type(bs) is not int or bs not in (32, 64, 128) for bs in batches) or len(set(batches)) != len(batches):
    raise ValueError('batches must be distinct entries from 32, 64, 128')
cleanup = args.get('cleanup', False)
if type(cleanup) is not bool or (cleanup and host != '90.90.93.79'):
    raise ValueError('cleanup is only authorized for the .79 test')
resume_root = args.get('resume_root')
root_pattern = '/root/ubx-ep32-relay-' + revision[:12] + r'\.[A-Za-z0-9]{8}'
if resume_root is not None and (not isinstance(resume_root, str) or not re.fullmatch(root_pattern, resume_root) or cleanup):
    raise ValueError('invalid prepared run directory or cleanup request')
occupancy_wait = args.get('occupancy_wait_seconds', 120)
if type(occupancy_wait) is not int or not 0 <= occupancy_wait <= 900:
    raise ValueError('occupancy wait must be 0..900 seconds')
endpoint = 'root@' + host
options = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=accept-new']
ssh = ['ssh', *options, endpoint]
work = Path(tempfile.mkdtemp(prefix='ep32-relay-', dir='.')).resolve()
state = {'host': host, 'revision': revision, 'batches': batches, 'tls': 'GitHub fetch only http.sslVerify=false'}


def command(stage, argv, timeout, input_data=None):
    state['stage'] = stage
    (work / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    result = subprocess.run(argv, input=input_data, capture_output=True, timeout=timeout)
    (work / (stage + '.stdout.log')).write_bytes(result.stdout)
    (work / (stage + '.stderr.log')).write_bytes(result.stderr)
    result.check_returncode()
    return result.stdout


try:
    if resume_root is not None:
        root = resume_root
        state['root'] = root
    else:
        command('ssh', ssh + ['test -r /usr/local/Ascend/ascend-toolkit/latest/set_env.sh'], 20)
        repo = work / 'TileXR'
        command('git-init', ['git', 'init', str(repo)], 15)
        command('git-fetch', ['git', '-C', str(repo), '-c', 'http.sslVerify=false', 'fetch', '--depth=1',
                              'https://github.com/LingquLab/TileXR.git', revision], 110)
        actual = command('git-revision', ['git', '-C', str(repo), 'rev-parse', 'FETCH_HEAD^{commit}'], 15)
        if actual.decode().strip() != revision:
            raise ValueError('fetched TileXR commit mismatch')
        archive = work / 'source.tar.gz'
        command('git-archive', ['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(archive), revision,
                                'experiments/intra_server_forward',
                                'dispatch/dispatch-release/cmake/AscendToolchain.cmake',
                                'dispatch/dispatch-release/include/ubx',
                                'dispatch/dispatch-release/testcase/generate_cases.py',
                                'dispatch/dispatch-release/tests/hardware/control.h',
                                'dispatch/dispatch-release/tests/hardware/control_plane.py',
                                'dispatch/dispatch-release/third_party/TileXR/include',
                                'tools/profiling/python/tilexr_profiling'], 30)
        root = command('mkdir', ssh + ['mktemp -d /root/ubx-ep32-relay-' + revision[:12] + '.XXXXXXXX'], 20).decode().strip()
        if not re.fullmatch(root_pattern, root):
            raise ValueError('unexpected server directory')
        state['root'] = root
        command('upload', ['scp', *options, str(archive), f'{endpoint}:{root}/'], 60)
        if cleanup:
            cleanup_script = Path(__file__).parent.parent / 'firsttwo79' / 'remote_cleanup.py'
            command('upload-cleanup', ['scp', *options, str(cleanup_script), f'{endpoint}:{root}/'], 45)
    script = Path(__file__).with_name('remote.sh').read_text(encoding='utf-8').encode('utf-8')
    cleanup_option = 'cleanup' if cleanup else 'keep'
    remote_args = ' '.join([root, cleanup_option, *map(str, batches)])
    environment = f'RELAY_OCCUPANCY_WAIT={occupancy_wait}'
    if resume_root is not None:
        environment += ' RELAY_USE_PREPARED_BUILD=1'
    result = command('remote', ssh + [environment + ' bash -s -- ' + remote_args],
                     occupancy_wait + 110 + 590 * len(batches), script)
    summary = json.loads(result)
    if args.get('trace_destination'):
        state['stage'] = 'download-traces'
        (work / 'state.json').write_text(json.dumps(state), encoding='utf-8')
        from download_traces import download
        summary['green_traces'] = download(ssh, root, revision, batches, Path(args['trace_destination']), work)
    report_modes = args.get('report_modes')
    if report_modes is not None:
        for batch in summary['measurements']:
            modes = {row['mode']: row for row in batch['modes']}
            batch['modes'] = [modes[mode] for mode in report_modes]
    print(json.dumps({**state, **summary}, separators=(',', ':')))
except (OSError, ValueError, subprocess.SubprocessError) as exc:
    print(json.dumps({**state, 'green_evidence': str(work),
                      'error_type': type(exc).__name__, 'exit': getattr(exc, 'returncode', None)}))
    raise SystemExit(1)
