"""保留旧版本标识误配失败窗证据，并仅CPU生成绑定当前版本的full资产。"""
import argparse
import json
from pathlib import Path
import sys

import inspect_failed_window as inspect
import prepare_e192_full_assets as prepare


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定旧标识full失败窗，按其实际6eec/06e身份只读65–68日志/记录/占用，保留48项718通过范围；随后仅CPU生成718/72d资产，不改安装包或启动NPU。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent
    diag=output/'evidence';diag.mkdir();params=diag/'args.json';params.write_text(json.dumps(dict(subject='e192_full_mte_a1'))+'\n',encoding='utf-8')
    original=sys.argv
    try:
        sys.argv=[inspect.__file__,'--args-file',str(params)]
        inspect.main()
    finally:sys.argv=original
    report=json.loads((diag/'failed-window-evidence.json').read_text(encoding='utf-8'))
    assert report['window_identity']['candidate']==prepare.LEGACY_CANDIDATE
    assert report['npu_workloads_started'] is False
    corrected=output/'corrected-assets';corrected.mkdir();params=corrected/'args.json';params.write_text('{}\n',encoding='utf-8')
    try:
        sys.argv=[prepare.__file__,'--args-file',str(params)]
        prepare.main()
    finally:sys.argv=original
    proof=json.loads((corrected/'e192-full-assets-proof.json').read_text(encoding='utf-8'))
    assert proof['candidate']==prepare.CANDIDATE and proof['wheel_sha256']==prepare.CURRENT_WHEEL and proof['identity_replacements']==2
    source=json.loads((corrected/'payload_full_e192.json').read_text(encoding='utf-8'))['host']
    snippets=[dict(line=i+1,text=line.strip()[:500]) for i,line in enumerate(source.splitlines())
        if any(key in line for key in ('build-result','build[','CONFIG[\'candidate\']','CONFIG[\'wheel_sha256\']'))][:8]
    print(json.dumps(dict(status='PASS',purpose='legacyfailedwindow evidence plus CPU identity correction only; no workload PASS',
        npu_workloads_started=False,corrected_assets=str(corrected),candidate=proof['candidate'],wheel_sha256=proof['wheel_sha256'],
        host_sha256=proof['host_sha256'],controller_sha256=proof['controller_sha256'],host_build_contract=snippets)),flush=True)


if __name__=='__main__':main()
