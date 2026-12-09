"""只读绿区电脑上保存的导出状态和错误类型，不重新打包、下载或运行NPU。"""
import argparse
import json
from pathlib import Path
import re


def main(args):
    work=Path.cwd()/'bandwidth-data-export';export=Path(args['export_dir'])
    result=dict(scope='read saved green-local export evidence only',npu_test_run=False,export_directory=str(export))
    summary=work/'summary.json'
    result['saved']=json.loads(summary.read_text(encoding='utf-8')) if summary.is_file() else {'present':False}
    result['local_receipts']=[]
    for path in sorted((export/'archives').glob('node*.json')):
        result['local_receipts'].append(json.loads(path.read_text(encoding='utf-8')))
    result['archives']=[dict(file=p.name,bytes=p.stat().st_size) for p in sorted((export/'archives').glob('node*.tar.gz*')) if p.is_file()]
    result['errors']=[]
    for path in sorted(work.glob('*.log')):
        lines=path.read_text(encoding='utf-8',errors='replace').splitlines()
        errors=[line[:260] for line in lines if re.match(r'^(AssertionError|FileNotFoundError|PermissionError|ValueError|OSError|TimeoutError|ProbeError):',line)]
        if errors:result['errors'].append(dict(file=path.name,errors=errors[-2:]))
    result['report_exists']=(export/'report/BANDWIDTH_COMPARISON.html').is_file()
    print(json.dumps(result));return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
