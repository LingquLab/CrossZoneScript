"""Keep full qualification evidence green-local; emit a short phase receipt."""
import argparse
import contextlib
import hashlib
import json
import pathlib
import runpy
import socket
import subprocess
import traceback

from ssh_login import is_selected_green, ssh_options


REVISION = 'a6c557c4adeca7d6ce8dd839b70d4f55ea294a3b'
PHASES = {
    'build': 'ep32_build_rdma_api.py',
    'build_recover': 'ep32_build_rdma_api.py',
    'prepare': 'ep32_rdma_clock_prepare.py',
    'prepare_api': 'ep32_opt_prepare_api.py',
    'qualify': 'ep32_opt_qualify.py',
    'final_verify': 'ep32_verify_final.py',
    'final_cases': 'ep32_verify_final_cases.py',
    'final_resources': 'ep32_verify_final_resources.py',
    'final_ports': 'ep32_verify_final_port_recovery.py',
    'production_build': 'ep32_build_production.py',
    'production_dispatch': 'ep32_test_dispatch_production.py',
    'api': 'ep32_test_rdma_api_ready.py',
    'api_retry': 'ep32_test_rdma_api_after_cleanup.py',
    'dispatch': 'ep32_test_dispatch_api.py',
    'snapshot': 'ep32_test_dispatch_ready.py',
    'snapshot_retry': 'ep32_test_dispatch_once.py',
}


def receipt_path(phase):
    return pathlib.Path('ep32-' + REVISION[:12] + '-' + phase + '.json')


def claim_owner(phase):
    # Both green computers can receive the same HAPI command. Claim ownership
    # atomically on the shared coordinator before any archive transfer or launch.
    assert is_selected_green(), 'Only the user-selected original green computer may execute phases'
    identity = socket.gethostname() + '\n' + str(pathlib.Path.cwd().resolve())
    token = hashlib.sha256(identity.encode()).hexdigest()
    remote = '''import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); token=sys.argv[2]; phase=sys.argv[3]
root.mkdir(exist_ok=True)
claim=root/'validation-owner'
if phase=='build':
 try:
  with claim.open('x') as stream: stream.write(token)
 except FileExistsError: pass
assert claim.is_file() and not claim.is_symlink()
owner=claim.read_text()
print(json.dumps({'owns':owner==token,'owner':owner[:12]}))
'''
    completed = subprocess.run(
        ['ssh', *ssh_options(), 'root@90.90.93.86', 'python3', '-',
         '/root/deepep-rdma-' + REVISION[:12], token, phase],
        input=remote.encode(), capture_output=True, timeout=25)
    assert completed.returncode == 0, 'Cannot establish validation owner; no phase started'
    result = json.loads(completed.stdout)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
    phase = args['phase']
    assert phase in PHASES
    if not is_selected_green():
        print(json.dumps({'selected': False, 'phase': phase}, separators=(',', ':')))
        raise SystemExit(0)
    receipt = receipt_path(phase)
    log = receipt.with_suffix('.log')
    # An exclusive log claim prevents replay within this green session state.
    with log.open('x', encoding='utf-8') as stream:
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            passed = False
            error = None
            owner = None
            availability = None
            try:
                ownership = claim_owner(phase)
                owner = ownership['owner']
                assert ownership['owns'], 'Another green computer owns validation; no phase started'
                if phase == 'build_recover':
                    previous = json.loads(receipt_path('build').read_text())
                    assert previous['revision'] == REVISION and not previous['passed']
                    assert previous['error'] == 'CalledProcessError'
                    failed = receipt_path('build').with_suffix('.log').read_text()
                    assert "'clone'" in failed or "'fetch'" in failed
                elif phase != 'build':
                    built = 'build_recover' if receipt_path('build_recover').exists() else 'build'
                    previous = ('api_retry' if receipt_path('api_retry').exists() else 'api') if phase == 'dispatch' else built
                    prior = json.loads(receipt_path(previous).read_text())
                    assert prior['revision'] == REVISION and prior['passed'], 'Prerequisite phase has not passed'
                runpy.run_path(str(pathlib.Path(__file__).with_name(PHASES[phase])), run_name='__main__')
                if phase in ('build', 'build_recover'):
                    runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_dispatch_occupancy.py')), run_name='__main__')
                    availability = json.loads(pathlib.Path('ep32-dispatch-occupancy.json').read_text())
                passed = True
            except BaseException as exc:
                error = type(exc).__name__
                traceback.print_exc()
    result = {'revision': REVISION, 'phase': phase, 'passed': passed,
              'evidence': log.name}
    if availability is not None:
        result['devices_idle'] = all(host['idle'] == 16 and not host['busy'] and not host['unknown'] for host in availability['hosts'])
    if error:
        result['error'] = error
    if owner:
        result['owner'] = owner
    receipt.write_text(json.dumps(result), encoding='utf-8')
    output = json.dumps(result, separators=(',', ':'))
    assert len(output.encode()) <= 260
    print(output)
    raise SystemExit(0 if passed else 1)
