"""清理已结束测试的独立镜像根，核验已保存的 MTE 结果。"""
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys

import cleanup_image

ROOT = Path('/home/cyj/combine32-compare')
RUNTIME = Path('/home/cyj/verified32-sentinel/run-image.sh')


def main():
    # 先让外层 shell 离开临时树，避免它自己的 cwd 阻止卸载。
    text = RUNTIME.read_text()
    old = '    local status=$?\n    if python3 /home/cyj/combine32-compare/recipe/cleanup_image.py'
    new = '    local status=$?\n    cd / || return 1\n    if python3 /home/cyj/combine32-compare/recipe/cleanup_image.py'
    if old in text:
        assert text.count(old)==1
        text=text.replace(old,new)
        assert sp.run(['bash','-n'],input=text,text=True,capture_output=True).returncode==0
        RUNTIME.write_text(text)
    else:
        assert new in text, 'UNEXPECTED_RUNTIME_CLEANUP'
    pattern=re.compile(r'^(/home/cyj/verified32-sentinel/\.image-run\.[^/]+)(?:/|$)')
    stages=sorted({match.group(1) for line in Path('/proc/self/mountinfo').read_text().splitlines()
                   if (match:=pattern.match(line.split()[4]))})
    for name in stages:
        stage=Path(name)
        result=cleanup_image.cleanup(stage)
        print(json.dumps(dict(recovery_cleanup=result)),flush=True)
        assert result['after']==0,'STILL_BUSY_AFTER_OWNED_PROCESS_CLEANUP'
        shutil.rmtree(stage)
    case=ROOT/'sentinel-32p-bs32-smoke02-smoke-mte'
    validated=traces=0
    for output in case.glob('node*'):
        assert (output/'exit').read_text().strip()=='0'
        node_rank=int(output.name[4:])
        for rank in range(node_rank*8,node_rank*8+8):
            records=json.loads((output/('rank%02d.json'%rank)).read_text())
            row=records[-1]
            assert len(records)==2 and row['rank']==rank and row['world_size']==32 and row['tokens']==32 and row['sentinel'] and not row['urma']
            assert row['mismatch']==row['nan']==row['tail_mismatch']==0
            phase=json.loads((output/('rank%02d-phase.json'%rank)).read_text())
            assert phase['complete'] and phase['records']>0 and phase['dropped']==0
            validated+=1;traces+=1
    assert validated==traces==8
    remaining=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    assert remaining==0
    print(json.dumps(dict(recovered_mte_ranks=validated,complete_traces=traces,output_check='PASS',temporary_mounts=remaining)))
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('CLEANUP_RECOVERY_FAILED',type(error).__name__,str(error)[:180])
        sys.exit(1)
