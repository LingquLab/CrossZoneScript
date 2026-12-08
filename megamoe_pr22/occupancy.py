"""只读查询八台机器 0–7 卡的当前进程占用，不启动测试。"""
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
from pathlib import Path

from common import HOSTS, folder, options, remote


def main():
    assert options() == {}
    saved = folder('occupancy')
    checker = Path(__file__).with_name('check_npu_status.py').read_text(encoding='utf-8')
    code = r'''import datetime,json,subprocess,sys
config=dict(version=1,defaults=dict(devices=list(range(8)),probe_timeout_seconds=12),environments=[dict(name=HOST,ssh='local')])
p=subprocess.run([sys.executable,'-B','-c',CHECKER,'-'],input=json.dumps(config).encode(),capture_output=True,timeout=35)
result=dict(host=HOST,probe_exit_code=p.returncode,safe_to_use=False,observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
try:
    data=json.loads(p.stdout)
    result['safe_to_use']=p.returncode==0 and data.get('safe_to_use') is True
    result['devices']=[dict(id=d['id'],state=d['state']) for e in data['environments'] for d in e['devices']]
except Exception:
    result['error']='occupancy_output_unrecognized'
print(json.dumps(result))
'''
    def inspect(host):
        return remote(host,'HOST='+repr(host)+'\nCHECKER='+repr(checker)+'\n'+code,saved,45)
    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes=list(pool.map(inspect,HOSTS))
    counts={state:sum(d['state']==state for row in nodes for d in row.get('devices',[])) for state in ('idle','busy','indeterminate')}
    counts['missing']=64-sum(counts.values())
    report=dict(read_only=True,observed_at_china=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
        all_64_devices_idle=all(row.get('safe_to_use') is True for row in nodes),counts=counts,nodes=nodes,npu_workloads_started=False)
    (saved/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__':main()
