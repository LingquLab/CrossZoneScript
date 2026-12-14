"""Repeat only the failed Pod-B CPU inventory using a tagged result line."""
import json
from pathlib import Path
import inspect_mixed_pods as inventory

if __name__=='__main__':
    inventory.GROUPS={'B32':[65,66,67,68]}
    result=inventory.jump(inventory.source(),150)
    cleanup=Path('D:/7_server_check/crose-zone/podc-m128-smallbs64-948612e9/campaign-orphan-cleanup.json')
    result['prior_cleanup']=json.loads(cleanup.read_text(encoding='utf-8')) if cleanup.is_file() else None
    work=Path('D:/7_server_check/crose-zone/podc-m128-mixedpods64-948612e9');work.mkdir(parents=True,exist_ok=True)
    (work/'environment-inventory-b32.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
