import json
import subprocess

from transport import find_ssh

REMOTE = r'''
import json
import pathlib
import subprocess

d = pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/candidate-bs128-m512-rdmaraw-v4')
receipt = d / 'diagnostic-receipt.json'
result = {'receipt_exists': receipt.exists()}
if receipt.exists():
    data = json.loads(receipt.read_text())
    result.update({k: data.get(k) for k in ('status', 'error', 'exit_code', 'elapsed_seconds',
                                            'neighbor_cleanup', 'header_sha256', 'raw_probe',
                                            'post_occupancy_rc')})
    phases = data.get('phases', {})
    result['phase_counts'] = {name: len(value) for name, value in phases.items()}
    result['phase_examples'] = {name: value for name, value in list(phases.items())[:3]}
    result['pid'] = data.get('pid')
    if data.get('pid'):
        p = subprocess.run(['ps', '-p', str(data['pid']), '-o', 'stat='], capture_output=True, text=True)
        result['launcher_process_state'] = p.stdout.strip() or 'absent'
    stderr = d / 'stderr.log'
    if stderr.exists():
        lines = stderr.read_text(errors='replace').splitlines()
        findings = [line.strip()[:350] for line in lines if
                    'entered after its deadline' in line or 'EP16_ID_DIAG' in line or
                    'NPU function error' in line or 'AssertionError:' in line or
                    'RuntimeError:' in line or 'EP16_RDMA_RAW' in line or
                    'Error:' in line or 'error:' in line or 'FAILED' in line]
        result['stderr_findings'] = findings[:12]
    stdout = d / 'stdout.log'
    if stdout.exists():
        lines = stdout.read_text(errors='replace').splitlines()
        findings = [line.strip()[:350] for line in lines if
                    'failed_phase' in line or '"phase": "dispatch.graph"' in line or
                    '"phase": "dispatch.check"' in line]
        result['stdout_findings'] = findings[:8]
print(json.dumps(result, separators=(',', ':')))
'''

p = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=REMOTE,
                   text=True, capture_output=True, timeout=45)
if p.returncode:
    raise RuntimeError('Read-only status query failed: ' + p.stderr[-300:])
print(p.stdout.strip())
