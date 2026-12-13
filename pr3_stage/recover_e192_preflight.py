"""读取E192预检落盘首错；仅在已证实缺少deep_gemm导入路径时修正独立CPU探针。"""
import argparse
import ast
import json
from pathlib import Path
import re
import sys


def safe(value):
    value=str(value)
    if re.search(r'(?i)password|secret|bearer|authorization|api[_-]?key|access[_-]?token|sk-[a-z0-9]{12}',value):return '[redacted]'
    return ''.join(c for c in value if c.isprintable())[:700]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：repair_missing_deep_gemm_import默认false；读取第1轮已保存错误与CPU模板。仅四机均明确ModuleNotFoundError:deep_gemm时，显式true可给CPU探针添加既有venv的sys.path并重验，不改系统/安装包，不启动NPU；其他原因只回传证据。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<=set(('repair_missing_deep_gemm_import',))
    output=args.args_file.resolve().parent
    previous=Path.cwd()/'runs/pr3-pod2-e192-preflight-20261213/1/execution'
    old=json.loads((previous/'e192-preflight-proof.json').read_text(encoding='utf-8'))
    assert old['num_experts']==192 and old['npu_workloads_started'] is False and len(old['nodes'])==4
    failures=[]
    for n in old['nodes']:
        row={k:n[k] for k in ('host','status','cpu_layout_status','exit_code','errors','reason','stage','npu_workloads_started') if k in n}
        row['errors']=[safe(x) for x in n.get('errors',[])][:6]
        failures.append(row)
    host=(previous/'host_e384_template.py').read_text(encoding='utf-8')
    controller=(previous/'controller_e384_template.py').read_text(encoding='utf-8')
    tree=ast.parse(host)
    flags=sorted({n.value for n in ast.walk(tree) if isinstance(n,ast.Constant) and isinstance(n.value,str) and n.value.startswith('--') and len(n.value)<80})
    snippets=[]
    for kind,text,needles in [('host',host,('args=','args =','WORKER_CODE','384')),('controller',controller,('run_id=','worker_sha256','reference','384'))]:
        snippets.extend(dict(kind=kind,text=safe(x.strip())) for x in [x for x in text.splitlines() if any(v in x for v in needles)][:4])
    evidence=dict(status='PASS',purpose='saved CPU failure recovery only; original preflight FAIL, not device PASS',
        original_execution_status='FAIL',npu_workloads_started=False,nodes=failures,
        host_argument_flags=flags,template_contract_lines=snippets,
        sdk=old['sdk'],workers=old['workers'],repair_attempted=False)
    (output/'e192-recovery-evidence.json').write_text(json.dumps(evidence,indent=2)+'\n',encoding='utf-8')
    exact_missing=all(any("ModuleNotFoundError: No module named 'deep_gemm'" in x for x in n.get('errors',[])) for n in old['nodes'])
    if config.get('repair_missing_deep_gemm_import',False) and exact_missing:
        evidence['repair_attempted']=True
        evidence['repair']='CPU-only sys.path points to existing /run/pr3-ep32-build/venv site-packages; packages unchanged'
        print(json.dumps(evidence),flush=True)
        import prepare_e192_green as prep
        prep.INNER="import sys\nsys.path.insert(0,'/run/pr3-ep32-build/venv/lib/python3.12/site-packages')\n"+prep.INNER
        folder=output/'repaired';folder.mkdir()
        params=folder/'args.json';params.write_text('{}\n',encoding='utf-8')
        original=sys.argv
        try:
            sys.argv=[prep.__file__,'--args-file',str(params)]
            prep.main()
        finally:sys.argv=original
    else:
        evidence['repair_skipped_reason']='Saved errors do not establish exact deep_gemm import-path issue; no speculative retry'
        print(json.dumps(evidence),flush=True)


if __name__=='__main__':main()
