"""经跳板在私有容器目录构建和部署，不运行测试二进制或启动 NPU。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import base64
import json
import shlex
import subprocess
import uuid

config = __CONFIG__
stage = Path('/dev/shm') / ('tilexr-warm20-prepare-4abdd6b8-' + uuid.uuid4().hex[:8])
stage.mkdir()


def ssh(node, command, **kwargs):
    return subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
                           '-p', str(node['port']), 'root@' + node['host'], command], **kwargs)


def receipt(process, label):
    (stage / (label + '.stdout.log')).write_bytes(process.stdout)
    (stage / (label + '.stderr.log')).write_bytes(process.stderr)
    try:
        value = json.loads(process.stdout)
    except (ValueError, UnicodeDecodeError):
        value = dict(status='MISSING_RECEIPT', exit=process.returncode)
    return value


builder = config['builder']
wrapper = 'import base64;exec(base64.b64decode(' + repr(config['build64']) + '))'
command = shlex.join(['docker', 'exec', '-i', builder['container'], builder['python'], '-c', wrapper])
process = ssh(builder, command, input=config['payload'].encode(), capture_output=True, timeout=650)
build = receipt(process, 'build')
result = dict(revision=config['revision'], npu_started=False, device_binary_executed=False,
              build=build, nodes=[], all_prepared=False, stage=str(stage))
if process.returncode or build.get('status') != 'PREPARED':
    (stage / 'result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    # 返回构建记录，由 Windows 准备入口保存并以非零状态报告失败。
    raise SystemExit(0)
process = ssh(builder, shlex.join(['docker', 'exec', builder['container'], 'tar', '-czf', '-',
                                 '-C', config['root'], 'install', 'prepare.json', 'source-revision.txt']),
              capture_output=True, timeout=60)
assert process.returncode == 0 and 0 < len(process.stdout) < 32 * 1024 * 1024, 'Compiled bundle retrieval failed'
bundle = process.stdout
(stage / 'bundle.tgz').write_bytes(bundle)


def deploy(node):
    try:
        inspect = ssh(node, shlex.join(['docker', 'inspect', '--format', '{{.Image}}', node['container']]),
                      capture_output=True, text=True, timeout=20)
        assert inspect.returncode == 0 and inspect.stdout.strip() == node['image_id'], 'Container image changed'
        wrapper = 'import base64;exec(base64.b64decode(' + repr(config['deploy64']) + '))'
        command = shlex.join(['docker', 'exec', '-i', node['container'], node['python'], '-c', wrapper])
        process = ssh(node, command, input=bundle, capture_output=True, timeout=100)
        value = receipt(process, 'deploy-' + str(node['suffix']))
        if process.returncode or value.get('sha256') != build['sha256']:
            value['status'] = 'PREFLIGHT_FAILED'
        return dict(node=node, record=value)
    except Exception as exc:
        return dict(node=node, record=dict(status='DEPLOY_FAILED', error_type=type(exc).__name__, npu_started=False))


with ThreadPoolExecutor(max_workers=4) as pool:
    result['nodes'] = list(pool.map(deploy, config['nodes']))
result['all_prepared'] = all(row['record'].get('status') == 'PREPARED' for row in result['nodes'])
(stage / 'result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
