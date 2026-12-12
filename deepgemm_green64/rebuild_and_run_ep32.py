"""编译修正后的2次幂拓扑候选，完成后自动续跑四机32p验证。"""
import argparse
import json
from pathlib import Path

from prepare_ep32_build import main as prepare
from run_ep32_direct import main as verify


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args()
    phase=args.args_file.parent/'phase.json'
    previous=Path.cwd()/'runs/pr3-green65-68-ep32-mte-urma-20261212/1/execution/ep32-mte.json'
    if previous.is_file():
        nodes=json.loads(previous.read_text(encoding='utf-8'))['nodes']
        cleanup=[dict(host=n.get('host'),after_idle=len(n.get('occupancy_after',{}))==8 and
                      all(v=='idle' for v in n.get('occupancy_after',{}).values()))
                 for n in nodes]
        print(json.dumps(dict(previous_attempt_cleanup=cleanup)),flush=True)
    phase.write_text(json.dumps(dict(stage='building_host'))+'\n')
    prepare()
    phase.write_text(json.dumps(dict(stage='running_ep32'))+'\n')
    verify()
    phase.write_text(json.dumps(dict(stage='completed'))+'\n')


if __name__=='__main__':
    main()
