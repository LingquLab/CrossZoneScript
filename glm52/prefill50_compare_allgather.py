"""Run remaining AllGather cases sequentially and preserve each stage before advancing."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
FILES = Path(__file__).resolve().parent
WORK = BASE / 'prefill50-allgather-comparison-1'


def verified_records(result):
    assert result['status'] == 'PASS'
    client = result['client']['result']
    peer = client['peer']
    records = client['records'] + peer['records']
    assert sorted((row['rank'], row['local_rank'], row['size']) for row in records) == [(rank, rank % 8, 16) for rank in range(16)]
    assert all(row['test_exit'] == row['native_test_exit'] == 0 for row in records)
    assert client['cleanup']['remaining_task_processes'] == peer['cleanup']['remaining_task_processes'] == 0
    root = next(row for row in records if row['rank'] == 0)
    assert root['correctness_validated'] and root['execution_result_valid']
    return root


smoke = verified_records(json.loads((BASE / 'glm52-prefill50-tilexr-smoke_4k.json').read_text()))
assert smoke['input_bytes_per_rank'] == 4096
fp8 = verified_records(json.loads((BASE / 'glm52-prefill50-hccl-payload-fp8_6m.json').read_text()))
assert fp8['datatype'] == 'fp8e4m3' and fp8['input_bytes_per_rank'] == 6291456
STAGES = (
    ('tilexr_6m', 'prefill50_tilexr.py', 'bytes_6m', 'glm52-prefill50-tilexr-bytes_6m.json'),
    ('hccl_bf16_6m', 'prefill50_hccl_payload.py', 'bf16_6m', 'glm52-prefill50-hccl-payload-bf16_6m.json'),
    ('hccl_bf16_12m', 'prefill50_hccl_payload.py', 'bf16_12m', 'glm52-prefill50-hccl-payload-bf16_12m.json'),
    ('tilexr_12m', 'prefill50_tilexr.py', 'bytes_12m', 'glm52-prefill50-tilexr-bytes_12m.json'),
)
# Existing result files require a separate state review; never overwrite or replay them.
assert all(not (BASE / filename).exists() for _, _, _, filename in STAGES)
WORK.mkdir(mode=0o700, exist_ok=False)
result = {'status': 'RUNNING', 'started_unix': time.time(), 'sequential': True, 'stages': [], 'qualification_reused': 'hccl-smoke-6', 'byte_carrier_dtype': 'int32', 'model_replacement_tested': False}
state_path = WORK / 'status.json'


def save():
    state_path.write_text(json.dumps(result))


save()
try:
    for label, entry, case, filename in STAGES:
        args_path = WORK / (label + '-args.json')
        args_path.write_text(json.dumps({'case': case}))
        stage = {'case': label, 'status': 'IN_PROGRESS', 'started_unix': time.time()}
        result['stages'].append(stage)
        save()
        with (WORK / (label + '.stdout')).open('wb') as out, (WORK / (label + '.stderr')).open('wb') as err:
            process = subprocess.Popen([sys.executable, str(FILES / entry), '--args-file', str(args_path)], stdout=out, stderr=err, stdin=subprocess.DEVNULL)
            stage['controller_pid'] = process.pid
            save()
            try:
                stage['controller_exit'] = process.wait(timeout=590)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                stage.update(controller_exit=124, status='CONTROLLER_TIMEOUT_REMOTE_STATE_REQUIRES_INSPECTION')
                save()
                raise
        assert stage['controller_exit'] == 0, 'Stage failed; inspect saved evidence before continuation'
        root = verified_records(json.loads((BASE / filename).read_text()))
        stage.update(status='PASS', finished_unix=time.time(), root_result=root)
        save()
    result['status'] = 'PASS'
except Exception as error:
    result.update(status='FAIL', error_class=type(error).__name__)
    raise
finally:
    result['finished_unix'] = time.time()
    save()
output = json.dumps({'status': result['status'], 'sequential': True, 'comparison_scope': '16 ranks, host elapsed; TileXR transfers INT32 bit patterns at matching byte sizes, tensor integration unverified', 'hccl_fp8_6m_root_result': fp8, 'stages': [{key: row[key] for key in ('case', 'status', 'root_result')} for row in result['stages']], 'model_replacement_tested': False})
assert len(output.encode()) < 16000
print(output)
