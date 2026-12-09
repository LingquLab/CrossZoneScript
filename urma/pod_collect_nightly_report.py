"""在机器端只用CPU整理已保存结果，不启动监控、用例或NPU。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport


def main(args):
    work=Path.cwd()/'nightly-result-report';transport=PodTransport(args,work)
    source=Path(__file__).with_name('nightly_report.py').read_text()
    code='\n'.join(["__name__='nightly_report'",'ROOT='+repr('/opt/tilexr-comm-nightly-86d5'),'EXPECTED_RUN='+repr(args['run_id']),'GENERATOR_SOURCE='+repr(source),source,
                    "result=write_report(ROOT,EXPECTED_RUN,GENERATOR_SOURCE);print(json.dumps(dict(result,node=0),ensure_ascii=False))"])
    result=transport.call(0,code,120,'generate-report')
    (work/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))
    return 0 if result.get('status')=='REPORT_READY' and result.get('transport_exit')==0 else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
