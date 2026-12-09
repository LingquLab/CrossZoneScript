"""仅在绿区本地更新Markdown中文表头和单位；校验所有结果数值及测量文件保持不变。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

from bandwidth_comparison import write_markdown_document
from mem32_compact_report import write_compact_report


def result_rows(text):
    return [line for line in text.splitlines() if re.match(r'^\| (?:5120|5280|10240|base|groups32|groups64|ratio|tails|burst) \|',line)]


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main(args):
    root=Path(args['export_dir']);reports=root/'report'
    manifest={k.replace('\\','/'):v for k,v in json.loads((root/'REPORT_FILES.json').read_text(encoding='utf-8')).items()}
    inputs={name:sha(reports/name) for name in ('cases.json','SOURCE_MANIFEST.json','bandwidth_by_condition.csv','bandwidth_pairs.csv')}
    for name,digest in inputs.items():assert manifest['report/'+name]['sha256']==digest,'REPORT_INPUT_CHANGED: '+name
    metadata=json.loads((reports/'SOURCE_MANIFEST.json').read_text(encoding='utf-8'))
    targets=['POD94_BANDWIDTH_REPORT.md','POD94_BANDWIDTH_DETAILS.md']
    old={name:(reports/name).read_text(encoding='utf-8') for name in targets}
    backup=reports/'before_header_update';backup.mkdir(exist_ok=True)
    for name in targets:
        if not (backup/name).exists():shutil.copyfile(reports/name,backup/name)
    write_compact_report(reports/'cases.json',reports/targets[0],metadata)
    write_markdown_document(reports/'cases.json',reports/targets[1],implementation='mem32-ring8')
    for name in targets:
        text=(reports/name).read_text(encoding='utf-8')
        assert result_rows(old[name])==result_rows(text),'RESULT_VALUES_CHANGED: '+name
    assert inputs=={name:sha(reports/name) for name in inputs},'MEASUREMENT_INPUTS_CHANGED'
    for name in ('bandwidth_comparison.py','mem32_compact_report.py'):
        target=reports/('analyse_bandwidth.py' if name=='bandwidth_comparison.py' else name)
        shutil.copyfile(Path(__file__).with_name(name),target)
    for path in reports.iterdir():
        if path.is_file():manifest[path.relative_to(root).as_posix()]=dict(bytes=path.stat().st_size,sha256=sha(path))
    (root/'REPORT_FILES.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    result=dict(status='CHINESE_HEADERS_AND_UNITS_UPDATED',report_markdown=str(reports/targets[0]),
                sha256=sha(reports/targets[0]),data_rows=len(result_rows(old[targets[0]])),
                values_unchanged=True,measurement_inputs_unchanged=True,npu_test_run=False,
                columns=['通信耗时P50（μs）','每rank总有效带宽（GB/s/rank）','每rank同节点带宽（GB/s/rank）'])
    (root/'REPORT_HEADERS_UPDATE.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result));return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
