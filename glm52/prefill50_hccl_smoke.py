"""Run one bounded 16-rank AICPU AllGather after a fresh occupancy check."""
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
WORK = '/home/ma-user/.cache/glm52-prefill-f0e03742/hccl-smoke-5'
source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {t.id: ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name) and t.id in ('HOST', 'KEY')}
prior = json.loads((BASE / 'glm52-prefill50-mpi-cpu-probe-3.json').read_text())
assert prior['status'] == 'PASS' and prior['client']['result']['cleanup']['remaining_task_processes'] == 0
remote = Path(__file__).with_name('prefill50_mpi_cpu_remote.py').read_text()
helper = Path(__file__).with_name('prefill50_hccl_smoke_rank.py').read_text()
for code in (remote, helper):
    compile(code, 'staged script', 'exec')
token = secrets.token_hex(32)


def ssh(port, text, label, timeout=350):
    command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -']
    p = subprocess.run(command, input=text, capture_output=True, text=True, timeout=timeout)
    (BASE / ('prefill50-hccl-smoke5-' + label + '-' + str(port) + '.stderr')).write_text(p.stderr)
    (BASE / ('prefill50-hccl-smoke5-' + label + '-' + str(port) + '.stdout')).write_text(p.stdout)
    result = {'port': port, 'exit': p.returncode}
    if p.stdout.strip():
        try:
            result['result'] = json.loads(p.stdout)
        except ValueError:
            result['stdout_json_valid'] = False
    return result


def stage(pair):
    port, rank, ip = pair
    configuration = {'token': token, 'port': 29799, 'kernel_launch_requested': True, 'ip': ip}
    text = "import base64,concurrent.futures,hashlib,json,pathlib,re,runpy,subprocess,time\np=pathlib.Path(" + repr(WORK) + ")\n"
    text += "receipt=json.loads((p.parent/'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())\nassert hashlib.sha256(pathlib.Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest()==receipt['boot_sha256']\n"
    text += "previous=runpy.run_path(str(p.parent/'mpi-cpu-probe-3/mpi_agent.py'))\nassert not previous['owned_processes'](), 'previous CPU test processes remain'\n"
    text += "old=runpy.run_path(str(p.parent/'hccl-smoke-1/mpi_agent.py'))\nassert not old['owned_processes'](), 'previous HCCL test processes remain'\n"
    text += "staged=p.parent/'hccl-smoke-2/mpi_agent.py'\nif staged.is_file():\n old=runpy.run_path(str(staged))\n assert not old['owned_processes'](), 'previous staged HCCL processes remain'\n"
    text += "staged=p.parent/'hccl-smoke-3/mpi_agent.py'\nif staged.is_file():\n old=runpy.run_path(str(staged))\n assert not old['owned_processes'](), 'previous HCCL run processes remain'\n"
    text += "staged=p.parent/'hccl-smoke-4/mpi_agent.py'\nif staged.is_file():\n old=runpy.run_path(str(staged))\n assert not old['owned_processes'](), 'previous prepared HCCL processes remain'\n"
    text += "rank=" + str(rank) + "\ndef check(device):\n try:q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8)\n except subprocess.TimeoutExpired:return {'device':device,'pids':[],'allowed':False,'probe_exit':124,'recognized':False}\n ids=[int(x) for x in re.findall(r'Process id\\s*:\\s*(\\d+)',q.stdout)]\n recognized=bool(re.search(r'NPU ID\\s*:\\s*'+str(device)+r'(?:\\s|$)',q.stdout))\n allowed=q.returncode==0 and (bool(ids) or recognized) and all(rank==1 and device==0 and pid==1520434 for pid in ids)\n return {'device':device,'pids':ids,'allowed':allowed,'probe_exit':q.returncode,'recognized':recognized,'stdout_bytes':len(q.stdout.encode()),'stderr_bytes':len(q.stderr.encode())}\nwith concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(check,range(8)))\npreflight={'status':'PRECHECKED','observed_unix':time.time(),'devices':devices,'kernel_launch':False}\nevidence=p.parent/'hccl-smoke-5-preflight.json'\nassert not evidence.exists(), 'preflight evidence already exists; inspect without replay'\nevidence.write_text(json.dumps(preflight))\nif not all(d['allowed'] for d in devices):\n preflight['status']='PREFLIGHT_NOT_ALLOWED'\n print(json.dumps(preflight))\n raise SystemExit(2)\n"
    text += "binary=p.parent/'hccltest-build-1/src/bin/all_gather_test'\nassert hashlib.sha256(binary.read_bytes()).hexdigest()=='e76c5ed9dfe459be781b7b257e1ac4457e44a4b20f8b9b31fcdffa7a501932ee'\np.mkdir(exist_ok=False,mode=0o700)\n"
    text += "(p/'config.json').write_text(" + repr(json.dumps(configuration)) + ");(p/'config.json').chmod(0o600)\n"
    for name, code in (('mpi_agent.py', remote), ('rank_probe.py', helper)):
        text += "code=base64.b64decode(" + repr(base64.b64encode(code.encode()).decode()) + ")\ncompile(code,'staged code','exec')\n(p/" + repr(name) + ").write_bytes(code);(p/" + repr(name) + ").chmod(0o700)\n"
    text += "print(json.dumps({'status':'STAGED','devices':devices,'kernel_launch':False,'runtime_sha256':hashlib.sha256((p/'mpi_agent.py').read_bytes()).hexdigest()}))\n"
    compile(text, 'stage', 'exec')
    return ssh(port, text, 'stage', 50)


def run(port, mode):
    text = 'import runpy,sys\nsys.argv=[' + repr(WORK + '/mpi_agent.py') + ',' + repr(mode) + ']\nrunpy.run_path(sys.argv[0],run_name="__main__")\n'
    return ssh(port, text, mode)


result = {'kernel_launch_requested': True, 'stages': [], 'status': 'FAIL'}
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        result['stages'] = list(pool.map(stage, [(31414, 0, '4.30.108.8'), (30138, 1, '4.30.12.153')]))
    assert all(row['exit'] == 0 for row in result['stages']), 'HCCL staging/preflight failed'
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        server = pool.submit(run, 30138, 'server')
        client = pool.submit(run, 31414, 'launch')
        result['client'] = client.result()
        result['server'] = server.result()
    result['status'] = 'PASS' if result['client']['exit'] == 0 and result['client'].get('result', {}).get('status') == 'PASS' and result['server']['exit'] == 0 and result['server'].get('result', {}).get('status') == 'PASS' else 'FAIL'
finally:
    (BASE / 'glm52-prefill50-hccl-smoke-5.json').write_text(json.dumps(result))
assert result['status'] == 'PASS', 'HCCL smoke failed; inspect saved result without repeating'
output = json.dumps(result)
assert len(output.encode()) < 48000
print(output)
