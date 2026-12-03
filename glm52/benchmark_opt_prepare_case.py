"""Create the selected multi-Jetty case from private templates and validate both nodes."""
import argparse
import ast
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
arguments = json.loads(Path(parser.parse_args().args_file).read_text())
assert set(arguments) == {'source_root'}
source = Path(arguments['source_root'])
if os.name == 'nt':
    source = Path(chr(92) * 2 + '?' + chr(92) + str(source))
assert source.name == 'UB_MicroBenchmark-v2-arbitrary-grain-20260916'
fixture = source / 'test_case/tilexr/arbitrary_grain_validation_20260916/new_g8'
op = json.loads((fixture / 'op.json').read_text())
config = json.loads((fixture / 'new_config.json').read_text())
original_data = {key: op['data_para'].get(key) for key in ('wqe_size', 'source_wqe_stride', 'destination_wqe_stride', 'wqes_per_slot')}
for key in ('source_wqe_stride', 'destination_wqe_stride'):
    stride = op['data_para'].get(key)
    if stride == original_data['wqe_size']:
        op['data_para'][key] = 4096
    else:
        assert stride in (None, 0, 1), 'Noncontiguous template stride needs explicit interpretation before testing'
assert op['data_para'].get('wqes_per_slot', 1) == 1
op['data_para'].update(wqe_size=4096, repeat_num=1536, wqes_per_slot=1, rank_send_bytes=94371840)
op['micro_arch_para'].update(participant_ranks=list(range(16)), local_rank_size=8, fullmesh_enabled=True, die0_clos_jetty_num=2, die1_clos_jetty_num=4, jetty_num=13, clos_destinations_per_jetty=4, receiver_rotation_wqes=8, rounds_per_launch=1)
BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
bootstrap = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(bootstrap).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {target.id: ast.literal_eval(node.value) for node in ast.parse(bootstrap).body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
remote = 'case_bundle=' + repr({'op': op, 'config': config}) + '\n' + Path(__file__).with_name('benchmark_opt_prepare_case_remote.py').read_text()
compile(remote, 'benchmark_case_preparation', 'exec')

def prepare(port):
    process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -'], input=remote, capture_output=True, text=True, timeout=170)
    (BASE / ('benchmark-opt-prepare-case-1-' + str(port) + '.stdout')).write_text(process.stdout)
    (BASE / ('benchmark-opt-prepare-case-1-' + str(port) + '.stderr')).write_text(process.stderr)
    row = {'port': port, 'exit': process.returncode}
    if process.returncode == 0:
        row['result'] = json.loads(process.stdout)
    return row

with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    hosts = list(pool.map(prepare, (31414, 30138)))
result = {'kernel_launch': False, 'hosts': hosts, 'original_template_data_fields': original_data}
(BASE / 'benchmark-opt-prepare-case-1.json').write_text(json.dumps(result))
assert all(row['exit'] == 0 and row['result']['status'] == 'PASS' for row in hosts), 'Configuration preparation failed; inspect saved evidence without launching NPUs'
output = json.dumps(result)
assert len(output.encode()) < 28000
print(output)
