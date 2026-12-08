"""读取失败节点的准备日志并检查认证链路；不修改环境、不启动 NPU。"""
import argparse
import json
from pathlib import Path
import re

from native_ssh_probe import classify_error, probe
from pod_transport import PodTransport


def main(args):
    revision = args['revision']
    assert re.fullmatch('[0-9a-f]{40}', revision)
    work = Path.cwd() / ('dispatch-preflight-diagnostic-' + revision[:12])
    work.mkdir(exist_ok=True)
    transport = PodTransport(args, work)
    run_id = 'pod94-preflight-' + revision[:12]
    source = "import json,pathlib\np=pathlib.Path(" + repr('/tmp/tilexr-dispatch-watch-' + run_id + '/prepare-command.log') + ")\n"
    source += "lines=p.read_text(errors='replace').splitlines() if p.is_file() else []\n"
    source += "print(json.dumps({'node':2,'saved_log_present':p.is_file(),'failure_excerpt':[line[:240] for line in lines[-6:]],'npu_test_run':False}))\n"
    rows = [transport.call(2, source, 40, 'saved-prepare-error')]
    # 本地验证 askpass 与文档一致，并读取服务端认证方式；此步骤不提交密码。
    auth = probe(dict(credential_file=args['credential_file'], host=transport.hosts[6], mode='auth-diagnosis'))
    connected = transport.call(6, "import json\nprint(json.dumps({'node':6,'status':'CONNECTED','npu_test_run':False}))\n", 40, 'read-only-connection')
    previous = Path.cwd() / 'dispatch-watch-pod94-base72-7f2dfa7f-20261208-b' / '6-run.log'
    old_category = classify_error(previous.read_text(errors='replace')) if previous.is_file() else None
    report = dict(scope='saved preparation logs and bounded authentication checks; no build or NPU operation',
                  saved_preparation=rows[0], authentication=auth, connectivity=connected,
                  prior_node6_failure_category=old_category)
    (work / 'summary.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
