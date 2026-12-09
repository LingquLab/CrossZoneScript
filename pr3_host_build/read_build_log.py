"""只读提取宿主canary构建日志的异常链和文件路径，不重放构建。"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import connect

parser = argparse.ArgumentParser(description='读取宿主canary失败日志的异常链，不运行候选或设备命令')
parser.add_argument('--args-file', type=Path, required=True, help='当前必须为空对象，路径从已保存canary回执取得')
assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
saved = Path.cwd() / 'run/pr3-host-build-84048d5e3053/build-canary/result.json'
report = json.loads(saved.read_text(encoding='utf-8'))
row = report['nodes'][0]
assert row['host'] == '141.61.94.143' and row['status'] == 'failed' and row['phase'] == 'build_host_wheel'
path = row['logs'] + '/build.log'
assert path.startswith('/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-host-build-84048d5e3053-')
client = connect(row['host'])
try:
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(15)
        with sftp.open(path, 'rb') as file:
            size = file.stat().st_size
            file.seek(max(0, size - 128 * 1024))
            lines = file.read(128 * 1024).decode('utf-8', errors='replace').splitlines()
    errors = [line.strip() for line in lines if re.search(
        r'RuntimeError:|ImportError:|ModuleNotFoundError:|FileNotFoundError:|OSError:|AttributeError:|Exception:|ERR\d+|cannot open|Failed to|No such file', line)]
    frames = [line.strip() for line in lines if re.match(r'^\s*File "', line)]
    clean = lambda line: re.sub(r'https?://\S+', '<redacted-url>', line)[:500]
    print(json.dumps(dict(action='read_saved_host_build_exception_chain_only', host=row['host'], log=path,
        errors=[clean(line) for line in errors[-6:]], traceback_frames=[clean(line) for line in frames[-8:]], npu_tests_run=False)))
finally:
    client.close()
