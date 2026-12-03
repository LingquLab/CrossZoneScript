"""Stage an isolated MPI agent and run two CPU ranks, without SSH credentials on nodes."""
import ast
import base64
import concurrent.futures
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import tempfile

BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
WORK = '/home/ma-user/.cache/glm52-prefill-f0e03742/mpi-cpu-probe-2'
source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {t.id: ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name) and t.id in ('HOST', 'KEY')}
remote = Path(__file__).with_name('prefill50_mpi_cpu_remote.py').read_text()
compile(remote, 'remote', 'exec')
token = secrets.token_hex(32)
prior = json.loads((BASE / 'glm52-prefill50-mpi-cpu-probe-1.json').read_text())
assert prior['status'] == 'FAIL' and prior['client']['exit'] == 1 and prior['server']['exit'] == 1


def ssh(port, text, label, timeout=140):
    command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -']
    p = subprocess.run(command, input=text, capture_output=True, text=True, timeout=timeout)
    (BASE / ('prefill50-mpi-cpu2-' + label + '-' + str(port) + '.stderr')).write_text(p.stderr)
    (BASE / ('prefill50-mpi-cpu2-' + label + '-' + str(port) + '.stdout')).write_text(p.stdout)
    result = {'port': port, 'exit': p.returncode}
    if p.stdout.strip():
        try:
            result['result'] = json.loads(p.stdout)
        except ValueError:
            result['stdout_json_valid'] = False
    if p.returncode != 0:
        result['error_classes'] = [line.split(':', 1)[0] for line in p.stderr.splitlines() if line.startswith(('AssertionError:', 'TimeoutError:', 'OSError:', 'ConnectionRefusedError:', 'FileExistsError:'))][-3:]
    return result


def stage(port, rank):
    configuration = {'token': token, 'port': 29793}
    rank_script = "import json,os,pathlib\np=pathlib.Path(__file__).parent\nr={k:int(os.environ[v]) for k,v in [('rank','OMPI_COMM_WORLD_RANK'),('local_rank','OMPI_COMM_WORLD_LOCAL_RANK'),('size','OMPI_COMM_WORLD_SIZE')]}\n(p/('rank-'+str(r['rank'])+'.json')).write_text(json.dumps(r))\n"
    compile(rank_script, 'rank-probe', 'exec')
    text = "import base64,hashlib,json,pathlib,runpy\np=pathlib.Path(" + repr(WORK) + ")\n"
    text += "previous=runpy.run_path(str(p.parent/'mpi-cpu-probe-1/mpi_agent.py'))\nassert not previous['owned_processes'](), 'previous CPU test processes remain'\n"
    if rank == 1:
        text += "old=json.loads((p.parent/'mpi-cpu-probe-1/server-result.json').read_text())\nassert old['final_cleanup']['remaining_task_processes']==0\n"
    text += "receipt=json.loads((p.parent/'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())\nassert hashlib.sha256(pathlib.Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest()==receipt['boot_sha256']\np.mkdir(exist_ok=False,mode=0o700)\n"
    text += "(p/'config.json').write_text(" + repr(json.dumps(configuration)) + ");(p/'config.json').chmod(0o600)\n"
    text += "code=base64.b64decode(" + repr(base64.b64encode(remote.encode()).decode()) + ")\ncompile(code,'mpi-agent','exec')\n(p/'mpi_agent.py').write_bytes(code);(p/'mpi_agent.py').chmod(0o700)\n"
    text += "(p/'rank_probe.py').write_text(" + repr(rank_script) + ")\n"
    text += "print(json.dumps({'status':'STAGED','kernel_launch':False,'runtime_sha256':hashlib.sha256(code).hexdigest()}))\n"
    return ssh(port, text, 'stage', 50)


def run(port, mode):
    text = 'import runpy,sys\nsys.argv=[' + repr(WORK + '/mpi_agent.py') + ',' + repr(mode) + ']\nrunpy.run_path(sys.argv[0],run_name="__main__")\n'
    return ssh(port, text, mode)


result = {'kernel_launch': False, 'stages': [], 'status': 'FAIL'}
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        result['stages'] = list(pool.map(lambda pair: stage(*pair), [(31414, 0), (30138, 1)]))
    assert all(row['exit'] == 0 for row in result['stages']), 'CPU probe staging failed'
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        server = pool.submit(run, 30138, 'server')
        client = pool.submit(run, 31414, 'launch')
        result['client'] = client.result()
        result['server'] = server.result()
    result['status'] = 'PASS' if result['client']['exit'] == 0 and result['client'].get('result', {}).get('status') == 'PASS' and result['server']['exit'] == 0 and result['server'].get('result', {}).get('status') == 'PASS' else 'FAIL'
finally:
    (BASE / 'glm52-prefill50-mpi-cpu-probe-2.json').write_text(json.dumps(result))
assert result['status'] == 'PASS', 'MPI CPU probe failed; inspect saved result without repeating'
output = json.dumps(result)
assert len(output.encode()) < 24000
print(output)
