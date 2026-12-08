"""读取失败批次的逐节点日志，不重启测试。"""
import json
from pathlib import Path
import shlex

from common import CONTAINER, HOSTS, ROOT, connect, options


def main():
    args = options()
    assert set(args) == {'label'}
    label = args['label']
    assert isinstance(label, str) and label.replace('-', '').replace('_', '').isalnum()
    paths = sorted((Path.cwd() / 'run/pr22').glob('benchmark-' + label + '-*/result.json'))
    assert paths, 'saved_benchmark_missing'
    saved = json.loads(paths[-1].read_text(encoding='utf-8'))
    run = saved.get('run', {})
    output = run.get('container_output')
    result = dict(read_only=True, operations_replayed=False, saved_path=str(paths[-1]),
                  stage=saved.get('stage'), reason=saved.get('reason'), run=run)
    if output:
        assert output.startswith(ROOT + '/.megamoe-runs/results/')
        inner = r'''import json
from pathlib import Path
root=Path(OUTPUT)
logs=[]
for directory in sorted(root.glob('megamoe_ep64_timer*')):
    for path in sorted(directory.glob('node*.log')):
        text=path.read_text(errors='replace')
        logs.append(dict(path=str(path),bytes=path.stat().st_size,tail=text[-5500:]))
print(json.dumps(dict(output=OUTPUT,node_logs=logs)))
'''
        program = 'OUTPUT=' + repr(output) + '\n' + inner
        client = connect(HOSTS[0])
        try:
            command = shlex.join(['docker', 'exec', CONTAINER, 'python3', '-B', '-c', program])
            _, stdout, stderr = client.exec_command(command, timeout=30)
            data = stdout.read()
            stderr.read()
            code = stdout.channel.recv_exit_status()
            result['log_read_exit_code'] = code
            if code == 0: result['evidence'] = json.loads(data)
        finally:
            client.close()
    # controller 尾部已由逐节点证据替代，避免重复证据挤占审阅预算。
    result['run'].pop('failure_log_tail', None)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
