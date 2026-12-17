"""Read the saved migration inventory only; do not copy files or rerun probes."""
import json
from pathlib import Path
import shlex
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pod2_32'))
import tilexr1216_ep16 as driver

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_pushonly_abba_ep16')


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    driver.OUTPUT=OUTPUT
    program='''import datetime,json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
receipt=root/'pod3-migration1217-inventory.json'
pause=root/'pushonlyabba1217/ep16/reports/pod2-paused.json'
rows=json.loads(receipt.read_text()) if receipt.is_file() else None
print(json.dumps(dict(stage='POD3_SAVED_MIGRATION_STATUS',
 checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
 inventory_receipt_exists=receipt.is_file(),inventory=rows,
 pod2_pause=json.loads(pause.read_text()) if pause.is_file() else None,
 probes_reexecuted=False,files_copied_by_this_query=0,new_npu_tests=0,
 absence_does_not_establish_nonexecution=True),separators=(',',':')),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote(program),timeout=45,label='saved-status')
    assert code==0 and len(rows)==1,'MIGRATION_SAVED_STATUS_QUERY_FAILED'
    (OUTPUT/'saved-status.json').write_text(json.dumps(rows[0],indent=2),encoding='utf-8')
    return 0


if __name__=='__main__':raise SystemExit(main())
