"""八机64卡只读占用快照；复用固定主机指纹，不改变持续监控状态。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import HOSTS, connect

REMOTE = '''from concurrent.futures import ThreadPoolExecutor
import json,subprocess
def query(device):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,timeout=4)
  if p.returncode:return dict(device=device,state='unknown',exit_code=p.returncode)
  pids=parse_pids(p.stdout.decode('utf-8'),device)
  return dict(device=device,state='occupied' if pids else 'unoccupied',process_count=len(pids),pids=pids[:16],pids_truncated=len(pids)>16)
 except Exception as exc:return dict(device=device,state='unknown',error_type=type(exc).__name__)
with ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(query,DEVICES))
print(json.dumps(dict(host=HOST,devices=devices)))
'''


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def main():
    parser = argparse.ArgumentParser(description='八机64卡只读进程占用快照，不启动工作负载或修改持续监控')
    parser.add_argument('--args-file', type=Path, help='Bridge参数JSON；本次必须为空对象')
    parser.add_argument('--inventory', type=Path, default=Path(__file__).with_name('env_list.json'),
                        help='v1设备清单，默认同目录env_list.json；仅允许当前已授权八机0–7卡')
    args = parser.parse_args()
    assert not args.args_file or json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    inventory = json.loads(args.inventory.read_text(encoding='utf-8'))
    assert inventory['version'] == 1
    assert [row['host'] for row in inventory['environments']] == HOSTS
    assert inventory['defaults']['devices'] == list(range(8))
    assert inventory['defaults']['user'] == 'root' and inventory['defaults']['port'] == 22
    saved = Path.cwd() / 'run/npu-snapshots' / (datetime.now().strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8])
    saved.mkdir(parents=True, exist_ok=False)
    counts = Path(__file__).with_name('counts.py').read_text(encoding='utf-8')
    started = now()

    def inspect(host):
        client = None
        try:
            client = connect(host)
            program = 'HOST=' + repr(host) + '\nDEVICES=' + repr(inventory['defaults']['devices']) + '\n' + counts + '\n' + REMOTE
            stdin, stdout, stderr = client.exec_command('timeout -k 3s 12s python3 -u -B -c ' + shlex.quote(program), timeout=20)
            stdin.channel.shutdown_write()
            out, err = stdout.read(), stderr.read()
            code = stdout.channel.recv_exit_status()
            (saved / (host + '.stdout.log')).write_bytes(out)
            (saved / (host + '.stderr.log')).write_bytes(err)
            assert code == 0, 'snapshot_remote_failed'
            row = json.loads(out)
            assert row['host'] == host and len(row['devices']) == 8
            row['received_china'] = now()
            return row
        except Exception as exc:
            return dict(host=host, received_china=now(), error_type=type(exc).__name__,
                        devices=[dict(device=d, state='unknown') for d in inventory['defaults']['devices']])
        finally:
            if client is not None:
                client.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(inspect, HOSTS))
    totals = {name: sum(d['state'] == name for row in nodes for d in row['devices'])
              for name in ('occupied', 'unoccupied', 'unknown')}
    report = dict(action='process_occupancy_snapshot', started_china=started, ended_china=now(),
                  query_timeout_seconds=4, read_only=True, npu_workloads_started=False,
                  monitor_state_modified=False, totals=totals, nodes=nodes,
                  all_probes_succeeded=totals['unknown'] == 0, saved_report=str(saved / 'result.json'))
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
