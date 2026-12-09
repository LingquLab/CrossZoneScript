"""只读提取本任务下载失败类型和缓存文件清单；不重放下载。"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import connect

parser = argparse.ArgumentParser(description='读取已失败宿主依赖日志的紧凑异常信息，不重放命令')
parser.add_argument('--args-file', type=Path, required=True, help='必须为空JSON对象，路径从既有PC回执取得')
assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
p = Path.cwd() / 'run/pr3-host-dependencies-20261209/result.json'
receipt = json.loads(p.read_text(encoding='utf-8'))['dependency_cache']
assert receipt['status'] == 'failed' and receipt['phase'] == 'resolve_host_dependency_wheels'
root = receipt['root']
assert re.fullmatch('/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-host-dependencies-[0-9T]+-[0-9a-f]+', root)
client = connect('141.61.94.143')
try:
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(15)
        path = root + '/logs/download-dependencies.log'
        with sftp.open(path, 'rb') as file:
            size = file.stat().st_size
            file.seek(max(0, size - 128 * 1024))
            content = file.read(128 * 1024).decode('utf-8', errors='replace')
        errors = [line.strip() for line in content.splitlines()
                  if re.match(r'^(?:[\w.]+(?:Error|Exception)|ERROR:)', line)]
        errors = [re.sub(r'https?://\S+', '<redacted-url>', line)[:400] for line in errors]
        files = [dict(name=row.filename, size=row.st_size) for row in sftp.listdir_attr(root + '/wheelhouse')][:64]
    print(json.dumps(dict(action='read_failure_details_only', host='141.61.94.143', phase=receipt['phase'],
        log=path, error_lines=errors[-6:], cached_files=files, npu_tests_run=False)))
finally:
    client.close()
