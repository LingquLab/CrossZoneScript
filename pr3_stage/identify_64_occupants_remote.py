"""查询57–64当前NPU占用者及有限父链；只读，不启动测试或发信号。"""
import datetime
import json
import os
from pathlib import Path
import pwd
import re
import types


def safe(value, limit=220):
    value = str(value)
    if re.search(r'(?i)bearer|password|secret|api[_-]?key|access[_-]?token|sk-[a-z0-9]{12}', value):
        return '[redacted]'
    return ''.join(c for c in value if c.isprintable())[:limit]


def main():
    resource = types.ModuleType('resource')
    exec(compile(RESOURCE_CODE, 'resource-probe', 'exec'), resource.__dict__)
    snapshot = resource.snapshot()
    boot = next(float(x.split()[1]) for x in Path('/proc/stat').read_text().splitlines() if x.startswith('btime '))
    hz = os.sysconf('SC_CLK_TCK')
    def process(pid):
        p = Path('/proc') / str(pid)
        row = dict(pid=pid)
        try:
            stat = (p/'stat').read_text().rsplit(')',1)[1].split()
            uid = p.stat().st_uid
            argv = (p/'cmdline').read_bytes().decode(errors='replace').split('\0')
            text = ' '.join(argv)
            env = dict(x.split('=',1) for x in (p/'environ').read_bytes().decode(errors='replace').split('\0')
                if '=' in x and x.split('=',1)[0] in ('MASTER_ADDR','MASTER_PORT','WORLD_SIZE','RANK'))
            paths = [safe(x) for x in argv if re.fullmatch(r'[A-Za-z0-9_./:@+\\-]+\.(?:py|sh|json|log)',x)]
            row.update(parent_pid=int(stat[1]), state=stat[0], uid=uid, user=pwd.getpwuid(uid).pw_name,
                executable=safe(Path(argv[0]).name), script_or_config_paths=paths[:5],
                cwd=safe(os.readlink(p/'cwd')), stdout=safe(os.readlink(p/'fd/1')),
                start_utc=datetime.datetime.fromtimestamp(boot+int(stat[19])/hz,datetime.timezone.utc).isoformat(),
                run_identifiers=list(dict.fromkeys(re.findall(r'ep(?:16|32|64)-[A-Za-z0-9_.-]{1,160}',text)))[:3],
                distributed={k:safe(v,80) for k,v in env.items()},
                matches_paused_run='ep64-native-urma-dispatch-full-mte-A1-eabf73e96f' in text)
        except (OSError,ValueError,KeyError,IndexError) as e:
            row['query_error']=type(e).__name__
        return row
    device_pids = sorted({pid for card in snapshot['cards'] for pid in card['pids']})
    rows = {}
    for pid in device_pids[:64]:
        cursor=pid
        for _ in range(7):
            if cursor<=1 or cursor in rows:
                break
            row=process(cursor);rows[cursor]=row
            if 'query_error' in row:
                break
            cursor=row['parent_pid']
    report=dict(host=HOST,status='queried',observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        read_only=True,npu_workloads_started=False,
        all_idle=snapshot['all_idle'],cards=[dict(device=c['device'],pids=c['pids'],query_rc=c['query_rc']) for c in snapshot['cards']],
        device_pids=device_pids,processes=list(rows.values()),
        limitation='OS user and process lineage identify workload ownership, not necessarily the human operator; no full command/environment export')
    assert len(json.dumps(report).encode())<24000
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
