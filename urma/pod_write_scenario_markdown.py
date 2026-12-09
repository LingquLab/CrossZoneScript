"""在绿区电脑按三个测试场景生成单份Markdown，并用已有样本核对MTE计时计算。"""
import argparse
import hashlib
import json
from pathlib import Path

from bandwidth_comparison import write_markdown_document
from scan_timing_audit import audit_memory_timing,audit_markdown


def main(args):
    root=Path(args['export_dir']);reports=root/'report';cases=reports/'cases.json'
    manifests={key.replace('\\','/'):value for key,value in json.loads((root/'REPORT_FILES.json').read_text(encoding='utf-8')).items()}
    expected=manifests['report/cases.json']['sha256']
    assert hashlib.sha256(cases.read_bytes()).hexdigest()==expected,'EXPORTED_CASES_CHANGED'
    output=reports/'POD94_BANDWIDTH_REPORT.md';result=write_markdown_document(cases,output)
    audit=audit_memory_timing(cases,root)
    text=output.read_text(encoding='utf-8');text=text.replace('### 结果解释范围',audit_markdown(audit)+'\n### 结果解释范围',1);output.write_text(text,encoding='utf-8')
    (reports/'MTE_TIMING_AUDIT.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    for path in (output,reports/'MTE_TIMING_AUDIT.json'):
        manifests[path.relative_to(root).as_posix()]=dict(bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    (root/'REPORT_FILES.json').write_text(json.dumps(manifests,ensure_ascii=False,indent=2),encoding='utf-8')
    result.update(status='SCENARIO_MARKDOWN_READY',sha256=hashlib.sha256(output.read_bytes()).hexdigest(),sections=['基础Dispatch带宽扫描','分组发送的带宽','按比例分流的带宽'],timing_audit=audit)
    work=Path.cwd()/'scenario-markdown-report';work.mkdir(exist_ok=True);(work/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result));return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
