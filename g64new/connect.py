# Runtime discovery using the ModelArts skill, bound to explicit new-job config.
import json, subprocess
from settings import load_request, gateway_command, evidence_dir, validate_discovery
from modelarts_workers import build_remote_script
args, config = load_request()
gateway = gateway_command(config, initial=True)
e = evidence_dir(config)
e.mkdir(parents=True, exist_ok=True)
limits = args.get('discovery_port_range', [30000, 30200, 31000])
assert len(limits) == 3 and 0 < limits[0] <= limits[1] <= limits[2] < 65536
script = build_remote_script(config['workers'], *limits, None, None, config['job_id'])
script = script.replace('StrictHostKeyChecking=no', 'StrictHostKeyChecking=accept-new').replace(', \"-o\", \"UserKnownHostsFile=/dev/null\"', '')
guard = 'import os, socket\nEXPECTED = ' + repr(config) + '\n'
guard += "assert os.environ.get('MA_JOB_NAME') == 'ma-job-' + EXPECTED['job_id'], 'gateway job mismatch'\n"
guard += "actual = os.environ.get('VC_WORKER_HOSTS', '').split(',')\n"
guard += "assert len(actual) == 8\n"
guard += "assert all(('ma-job-' + EXPECTED['job_id'] + '-worker-' + str(i) + '.') in name and socket.gethostbyname(name) == EXPECTED['workers'][i]['ip'] for i, name in enumerate(actual)), 'worker mapping mismatch'\n"
script = guard + script
p = subprocess.run(gateway + ['python3 -'], input=script.encode(), capture_output=True, timeout=200)
(e / 'connect.out').write_bytes(p.stdout)
(e / 'connect.err').write_bytes(p.stderr)
assert p.returncode == 0, 'ModelArts connect failed; inspect saved evidence'
lines = p.stdout.decode().splitlines()
d = json.loads(next(line[len('__MA_JSON__'):] for line in reversed(lines) if line.startswith('__MA_JSON__')))
validate_discovery(config, d)
(e / 'workers.json').write_text(json.dumps(d, indent=2))
print(json.dumps(d))
