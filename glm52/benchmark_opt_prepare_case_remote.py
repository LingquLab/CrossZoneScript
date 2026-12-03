"""Validate private 16-rank configs with the provided CPU parser; do not initialize NPUs."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
WORK = ROOT / 'benchmark-opt-96m16p-1'
PROJECT = WORK / 'source/UB_MicroBenchmark-v2-arbitrary-grain-20260916'
SOURCE = PROJECT / 'src/runtime/aiv_urma_test_with_tilexr'
CASE = WORK / 'case-96m16p-g8-1'
receipt = json.loads((ROOT / 'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())
boot = hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest()
assert boot == receipt['boot_sha256']
node = {'7b9445c32529261d46148d14375074c40d608ce042e849d100c1e334d639f28e': 0, 'd3f1f0200e979062374a2840f4c86d9dae2e30e7e7cd60f70dc59935844cef00': 1}[boot]
assert json.loads((WORK / 'build-arbitrary-1.json').read_text())['status'] == 'PASS'
binary = WORK / 'build-arbitrary-1/aiv_urma_tilexr'
assert hashlib.sha256(binary.read_bytes()).hexdigest() == '5215eec6ed3db5b8a98f4abc206cac65648c161f0271733f8626aeb039a70ea4'
CASE.mkdir(mode=0o700, exist_ok=False)
state = {'status': 'RUNNING', 'kernel_launch': False, 'node': node, 'case': str(CASE), 'started_unix': time.time(), 'logical_input_bytes_per_rank': 100663296, 'network_bytes_per_rank': 94371840, 'p2p_bytes_per_peer': 6291456, 'rank_configs': []}

def save():
    (CASE / 'prepare.json').write_text(json.dumps(state))

save()
try:
    probe_source = PROJECT / 'tests/config_probe.cpp'
    assert probe_source.is_file()
    probe = CASE / 'config_probe'
    command = ['g++', '-O2', '-std=c++17', str(probe_source), str(SOURCE / 'common/config.cpp'), '-I' + str(PROJECT / '3rd/nlohmann_json/single_include'), '-I' + str(SOURCE / 'common'), '-o', str(probe)]
    compiled = subprocess.run(command, capture_output=True, timeout=60)
    (CASE / 'probe-build.stdout').write_bytes(compiled.stdout)
    (CASE / 'probe-build.stderr').write_bytes(compiled.stderr)
    assert compiled.returncode == 0, 'CPU config parser build failed; no NPU launch'
    op = case_bundle['op']
    assert op['operator'] == 'write_bw_alltoall'
    assert op['data_para']['wqe_size'] * op['data_para']['repeat_num'] == 6291456
    assert op['data_para']['rank_send_bytes'] == 6291456 * 15
    assert op['micro_arch_para']['participant_ranks'] == list(range(16))
    (CASE / 'op.json').write_text(json.dumps(op))
    root_path = Path('/etc/hccl_rootinfo.json')
    root_data = json.loads(root_path.read_text())
    original_root_sha = hashlib.sha256(root_path.read_bytes()).hexdigest()
    topology = root_data.get('topo_file_path')
    normalized = False
    if isinstance(topology, str) and not Path(topology).is_absolute():
        resolved = (root_path.parent / topology).resolve()
        assert resolved.is_file(), 'Relative topology path unresolved; no NPU launch'
        root_data['topo_file_path'] = str(resolved)
        normalized = True
    (CASE / 'hccl_rootinfo.json').write_text(json.dumps(root_data))
    for rank in range(node * 8, node * 8 + 8):
        config = json.loads(json.dumps(case_bundle['config']))
        config['comm0']['rank_range'] = [rank % 8, rank % 8]
        config['comm0']['tilexr_rank'] = rank
        config['process0']['engine0']['comms']['comm0'] = [str(CASE / 'op.json')]
        path = CASE / ('rank-' + str(rank) + '.json')
        path.write_text(json.dumps(config))
        checked = subprocess.run([str(probe), str(path)], capture_output=True, text=True, timeout=10)
        (CASE / ('probe-rank-' + str(rank) + '.stdout')).write_text(checked.stdout)
        (CASE / ('probe-rank-' + str(rank) + '.stderr')).write_text(checked.stderr)
        assert checked.returncode == 0, 'CPU config probe failed; no NPU launch'
        parsed = json.loads(checked.stdout)
        flags = {key: value for key, value in parsed.items() if key.lower() in ('ok', 'valid', 'accepted', 'success', 'parse_ok', 'parsed') and isinstance(value, bool)}
        assert flags and all(flags.values()), 'CPU config probe did not confirm parse success; no NPU launch'
        selected = {key: value for key, value in parsed.items() if key in ('rank', 'device', 'local_rank_size', 'jetty_num', 'repeat_num', 'wqe_size', 'rank_send_bytes', 'rounds_per_launch', 'receiver_rotation_wqes', 'source_wqe_stride', 'destination_wqe_stride', 'wqes_per_slot') and isinstance(value, (str, int, float, bool))}
        state['rank_configs'].append({'rank': rank, 'device': rank % 8, 'parser_success': flags, 'parser_fields': selected})
    main = (SOURCE / 'opbase_test/aiv_urma_tilexr_main.cpp').read_text()
    state['native_environment_names'] = sorted(set(re.findall(r'"(TILEXR_[A-Z0-9_]+)"', main)))
    literals = re.findall(r'"((?:[^"\\]|\\.)*)"', main)
    state['native_metric_labels'] = [text[:150] for text in literals if re.search(r'VALIDATION|ALLTOALL|warmup|iteration|passed|latency|duration|throughput|RESULT', text, re.I) and not text.startswith('TILEXR_')][:45]
    lines = main.splitlines()
    state['native_tail_lines'] = [{'line': len(lines) - 7 + index, 'text': line.strip()[:220]} for index, line in enumerate(lines[-8:])]
    state.update(status='PASS', cpu_parser_binary_sha256=hashlib.sha256(probe.read_bytes()).hexdigest(), original_rootinfo_sha256=original_root_sha, rootinfo_snapshot_sha256=hashlib.sha256((CASE / 'hccl_rootinfo.json').read_bytes()).hexdigest(), rootinfo_rank_entries=len(root_data.get('rank_list', [])), topology_path_normalized=normalized, op_parameters=op)
except Exception as error:
    state.update(status='FAIL', error_class=type(error).__name__)
    raise
finally:
    state['finished_unix'] = time.time()
    save()
output = {key: value for key, value in state.items() if key != 'op_parameters'}
output['selected_op_parameters'] = {key: case_bundle['op'][key] for key in ('operator', 'data_para', 'micro_arch_para', 'simt_para')}
print(json.dumps(output))
