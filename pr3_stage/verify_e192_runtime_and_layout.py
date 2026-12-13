"""保留第1轮CPU前断言证据，改用已通过32p运行器重验E192 CPU布局。"""
import argparse
import json
from pathlib import Path
import re
import sys

from recover_e192_preflight import safe


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；读预检1保存stderr，验证未启动NPU；复用原32p COMMON.runtime镜像/宿主身份校验和既有venv解释器，独立重验CPU大小。无安装、无NPU发射，不重跑E384或触及64p。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent
    previous=Path.cwd()/'runs/pr3-pod2-e192-preflight-20261213/1/execution'
    proof=json.loads((previous/'e192-preflight-proof.json').read_text(encoding='utf-8'))
    assert proof['npu_workloads_started'] is False and len(proof['nodes'])==4
    errors=[]
    for suffix in range(65,69):
        p=previous/f'e192-cpu-layout-logs/e192-layout-{suffix}.stderr'
        assert p.is_file() and p.stat().st_size<65536
        lines=p.read_text(encoding='utf-8',errors='replace').splitlines()
        errors.append(dict(host='7.248.102.'+str(suffix),saved_stderr_bytes=p.stat().st_size,
            frames=[safe(x.strip()) for x in lines if re.search(r'File [\"\x27].*, line \d+|[A-Za-z]+Error:',x)][-7:]))
    evidence=dict(status='PASS',purpose='saved assertion boundary recovered; original preflight remainsFAIL',
        npu_workloads_started=False,original_errors=errors,
        correction='Reuse pinned32p COMMON.runtime manifest checks and /run/pr3-ep32-build/venv/bin/python3; remove erroneous64p image override')
    (output/'original-runtime-assertion.json').write_text(json.dumps(evidence,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(evidence),flush=True)
    import prepare_e192_green as prep
    folder=output/'recheck';folder.mkdir()
    params=folder/'args.json';params.write_text('{}\n',encoding='utf-8')
    original=sys.argv
    try:
        sys.argv=[prep.__file__,'--args-file',str(params)]
        prep.main()
    finally:sys.argv=original


if __name__=='__main__':main()
