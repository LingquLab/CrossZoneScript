"""Export the verified EP64 BS4 Perfetto files to the green workstation."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

here = Path(__file__).resolve().parent
root = here.parent
sys.path[:0] = [str(root/'ht_t32_e2e'), str(root/'alltoall')]
from green_auth import askpass_environment
from ssh_transport import HOST

identity = json.loads((here/'latest-profile.json').read_text())
revision = identity['revision']
digest = identity['kernel_sha256']
case = f'ht-multi-jetty-{revision[:8]}-ep64-bs4-fp32-profile'
ssh_options = ['-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=10', '-o', 'BatchMode=no',
               '-o', 'NumberOfPasswordPrompts=1', '-o', 'PreferredAuthentications=password',
               '-o', 'PubkeyAuthentication=no']
prefix = (root/'inter_server/run_mte_t4_remote.py').read_text().rsplit('if __name__ == ', 1)[0]
decoder = (root/'ht_tunable_workspace/profile.py').read_text()
renderer = (here/'render_profile.py').read_text()
script = '\n'.join((prefix, decoder, renderer, f'''
import traceback

case = MOUNT / {case!r}
try:
    result = render_profile(case, {revision!r}, {digest!r})
    result.update(status='rendered', remote_dir=str(case/'profile-export'))
except Exception as error:
    frame = traceback.extract_tb(error.__traceback__)[-1]
    result = dict(status='profile_unavailable', error_type=type(error).__name__,
                  function=frame.name, line=frame.lineno,
                  profile_dump_files=len(list((case/'bin').glob('*_profile.bin'))))
    if isinstance(error, AssertionError) and error.args and isinstance(error.args[0], tuple):
        result['validation'] = error.args[0]
print(json.dumps(result, separators=(',', ':')))
'''))
compile(script, '<bs4-profile-export>', 'exec')
options = json.loads(Path(sys.argv[2]).read_text()) if sys.argv[1:2] == ['--args-file'] else {}
if options.get('rank10_reclaim'):
    script = '\n'.join((prefix, (root/'ht_tunable_workspace/runtime.py').read_text(),
                        (here/'so_times.py').read_text(), (here/'rank10_reclaim.py').read_text(),
                        f'print(json.dumps(inspect_reclaim(MOUNT / {case!r}, {revision!r}, {digest!r})))'))
    compile(script, '<bs4-rank10-reclaim>', 'exec')
elif options.get('send_aivs'):
    script = '\n'.join((prefix, (here/'so_times.py').read_text(),
                        f'print(json.dumps(inspect_sender_aivs(MOUNT / {case!r}, {revision!r}, {digest!r})))'))
    compile(script, '<bs4-send-aivs>', 'exec')
elif options.get('so_times'):
    script = '\n'.join((prefix, (here/'so_times.py').read_text(),
                        f'print(json.dumps(inspect_so_times(MOUNT / {case!r}, {revision!r}, {digest!r})))'))
    compile(script, '<bs4-so-times>', 'exec')
elif options.get('analyze_wait'):
    analysis = (here/'profile_wait_cause.py').read_text()
    script = '\n'.join((prefix, analysis, f'''
profile = MOUNT / {case!r}
baseline = MOUNT / 'ht-multi-jetty-5aa7882e-ep64-bs4-fp32-poll-ab'
print(json.dumps(analyze(profile, baseline), separators=(',', ':')))
'''))
    compile(script, '<bs4-profile-wait-analysis>', 'exec')
if options.get('check_only'):
    print(json.dumps(dict(case=case, revision=revision, kernel_sha256=digest)))
    raise SystemExit
with askpass_environment() as environment:
    process = subprocess.run(['ssh', '-T', *ssh_options, HOST, 'python3', '-'],
                             input=script.encode(), env=environment, capture_output=True, timeout=300)
    if process.returncode:
        print(json.dumps(dict(status='remote_render_failed', ssh_exit=process.returncode)))
        raise SystemExit
    result = json.loads(process.stdout)
    if result.get('status') == 'rendered':
        output = Path('D:/project/tilexr-inter-server-sst')/case
        output.mkdir(parents=True, exist_ok=True)
        remote_dir = result.pop('remote_dir')
        for name, expected in result['sha256'].items():
            target = output/name
            if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
                continue
            temporary = output/(name+'.part')
            transfer = subprocess.run(['scp', '-q', *ssh_options, f'{HOST}:{remote_dir}/{name}', str(temporary)],
                                      env=environment, capture_output=True, timeout=120)
            if transfer.returncode or hashlib.sha256(temporary.read_bytes()).hexdigest() != expected:
                result.update(status='copy_failed', copy_failed_on=name)
                break
            temporary.replace(target)
        if result.get('status') == 'rendered':
            result['artifact_dir'] = str(output)
print(json.dumps(result, separators=(',', ':')))
