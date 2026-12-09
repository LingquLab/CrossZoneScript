#!/usr/bin/env python3
# 功能：仅处理已保存的64卡 profiler 数据并导出报告，不重跑采集或正确性测试。
# 资源：统计完成后停止本任务容器，原始数据和报告保留在绿区。
import argparse,json
from pathlib import Path
from pod_ops import Operations

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
assert args.get('use_saved_profile_exports') is True
op=Operations(args)
correct=json.loads((op.state/'full-correctness-summary.json').read_text())
assert correct['status']=='PASS' and correct['passed_ranks']==64
capture=json.loads((op.state/'full-performance-summary.json').read_text())
assert capture['status']=='CAPTURED' and capture['launch']['exit_code']==0
result=op.finish_tests()
assert result['status']=='PASS' and result['ranks']==64 and result['stopped_owned_containers']==8
(op.state/'saved-profile-final-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
