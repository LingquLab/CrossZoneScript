"""只读获取本会话保存的阶段结果和有界诊断，不重放任何动作。"""
import json
from pathlib import Path
import shlex

from common import HOSTS, ROOT, connect, options

PHASES = {'transport': ['pr22-transport.log'],
          'sync-containers': ['pr22-native-build.log', 'pr22-container-sync.log']}


def main():
    args = options()
    assert set(args) == {'phase'} and args['phase'] in PHASES
    phase = args['phase']
    candidates = sorted((Path.cwd() / 'run/pr22').glob(phase + '-*/result.json'))
    report = dict(read_only=True, phase=phase, saved_result_found=bool(candidates), operations_replayed=False)
    if candidates:
        report['saved_result'] = json.loads(candidates[-1].read_text(encoding='utf-8'))
        report['saved_path'] = str(candidates[-1])
    client = connect(HOSTS[0])
    try:
        logs = []
        for name in PHASES[phase]:
            command = 'tail -c 7500 -- ' + shlex.quote(ROOT + '/.git/' + name)
            _, stdout, stderr = client.exec_command(command, timeout=15)
            content = stdout.read().decode('utf-8', errors='replace')
            stderr.read()
            logs.append(dict(name=name, exit_code=stdout.channel.recv_exit_status(), tail=content))
        report['diagnostics'] = logs
    finally:
        client.close()
    print(json.dumps(report))


if __name__ == '__main__':
    main()
