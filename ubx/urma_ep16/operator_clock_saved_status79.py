"""只读提取校时测试的保存状态、阶段错误和构建日志，不启动NPU任务。"""
import argparse
import json
from pathlib import Path
import re
import runpy

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['host'] in ('root@90.90.93.79','root@90.90.93.188')
revision=args.get('revision','f58a9a00d28181eade4397188d58ae52417a005e')
assert re.fullmatch('[0-9a-f]{40}',revision)
trial=args.get('trial','trial1')
assert re.fullmatch('trial[0-9]+',trial)
prefix='server'+args['host'].rsplit('.',1)[1]+'-full-mixed-'+revision[:12]+'-'+trial
path=Path(prefix+'.green.json')
out=dict(saved_only=True,new_workload_launched=False,new_reboot_issued=False,receipt_exists=path.exists())
if path.is_file():out['receipt']=json.loads(path.read_text(encoding='utf-8'))
out['green_errors']={}
for suffix in ('.green.log','-prerequisites.green.log','-clock-build.green.log','-calibration.green.log','-remote.green.log','-saved.green.log'):
    log=Path(prefix+suffix)
    if not log.is_file():continue
    lines=log.read_text(encoding='utf-8',errors='replace').splitlines()
    hits=[line[-400:] for line in lines if re.search(r'error|failed|mismatch|no such|AssertionError|RuntimeError|Traceback',line,re.I)]
    if hits:out['green_errors'][log.name]=list(dict.fromkeys(hits))[-6:]
remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
query=r'''import json,pathlib,re
root=pathlib.Path('/root/ubx-ep16-urma-f58a9a00d281')
out={'root_exists':root.exists()}
for name in ('build-status.txt','build-revision'):
    path=root/name
    out[name]=path.read_text().strip() if path.is_file() else None
for name in ('build.log','clock-build.log','operator-full-trial1-run.log'):
    path=root/name
    if path.is_file():
        lines=path.read_text(errors='replace').splitlines()
        hits=[line[-300:] for line in lines if re.search(r'error:|fatal error|CMake Error|undefined reference|failed|AssertionError|RuntimeError',line,re.I)]
        out[name]=list(dict.fromkeys(hits))[-6:]
paths=['/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-source',
       '/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install',
       '/root/ubx-ep32-source-00ed054.iNcRKRtv/clock',
       '/root/ubx-ep32-source-00ed054.iNcRKRtv/clock-install']
out['clock_paths']={path:pathlib.Path(path).is_dir() for path in paths}
out['round_record_counts']={path.name:len(path.read_text().splitlines()) for path in (root/'operator-full-trial1/groups4-bs512').glob('rank*.jsonl') if 'trace' not in path.name}
calibration=root/'operator-full-trial1-calibration/clock-calibration'
out['calibration']={'model_count':len(list(calibration.glob('local*.model'))),'logs':{}}
for path in sorted(calibration.glob('local*.log')):
    lines=path.read_text(errors='replace').splitlines()
    hits=[line[-220:] for line in lines if re.search(r'error|failed|rejected|deadline|READY|synchronize|fit|invalid|mismatch',line,re.I)]
    out['calibration']['logs'][path.name]=dict(bytes=path.stat().st_size,messages=list(dict.fromkeys(hits))[-2:])
print(json.dumps(out,separators=(',',':')))
'''
query=query.replace('trial1',trial).replace('f58a9a00d281',revision[:12])
result=remote(args['host'],['python3','-I','-'],query.encode(),timeout=90)
Path(prefix+'-recovery.green.log').write_bytes(result.stdout+result.stderr)
assert result.returncode==0,'saved server state query failed'
out['server']=json.loads(result.stdout)
if len(json.dumps(out).encode())>10000:
    out.get('receipt',{}).pop('run',None)
value=json.dumps(out,separators=(',',':'))
assert len(value.encode())<11000
print(value)
