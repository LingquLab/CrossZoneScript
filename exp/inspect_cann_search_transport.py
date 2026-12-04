"""只读提取绿区保存的 CANN 搜索失败诊断，不重复搜索。"""
import argparse
import json
from pathlib import Path
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON，默认无；仅接受空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    path = Path.cwd() / 'exp-pr1-scan-cann-symbols-180.log'
    assert path.is_file(), 'missing_saved_search_transport_log'
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    selected = [line[:550] for line in lines if re.search(r'Error|Exception|Traceback|timed out|deadline|budget|incomplete|Permission denied', line)
                and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
    print(json.dumps(dict(inspection_complete=True, read_only=True, log=str(path),
                          diagnostics=list(dict.fromkeys(selected[:2] + selected[-5:])),
                          search_restarted=False, npu_tests_run=False)))


if __name__ == '__main__':
    main()
