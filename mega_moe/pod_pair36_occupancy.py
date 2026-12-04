#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""读取 3、6 号主机的 0 号卡进程内存表，返回占用判定所需字段。"""
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect


def main():
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    (Path.cwd() / "urma-bench").mkdir(exist_ok=True)
    script = r'''import json,pathlib,re,subprocess
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=10)
lines=p.stdout.splitlines()
assert len(p.stdout)<12000 and len(p.stderr)<4000
pids=re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)
processes=[]
for pid in pids[:24]:
    proc=pathlib.Path('/proc')/pid
    try:
        name=(proc/'comm').read_text().strip()
    except OSError:
        name=None
    processes.append({'pid':int(pid),'name':name})
print(json.dumps({'device':0,'exit':p.returncode,'stdout_lines':lines[:35],
                  'stderr_bytes':len(p.stderr.encode()),'pid_records':processes,
                  'has_empty_marker':'No process in device.' in p.stdout,
                  'has_process_label':'Process id' in p.stdout}))
assert p.returncode==0 and not p.stderr
'''
    success = True
    for index in (3, 6):
        client = None
        try:
            client = connect(index)
            stdin, out, err = client.exec_command(shlex.join([
                "timeout", "-k", "3", "20", "python3", "-c", script]), timeout=30)
            stdin.close()
            raw, errors = out.read(20000), err.read(4096)
            assert out.channel.recv_exit_status() == 0 and not errors
            print(json.dumps({"host_index": index, "occupancy": json.loads(raw)}))
        except Exception as exc:
            success = False
            print(json.dumps({"host_index": index, "error_type": type(exc).__name__}))
        finally:
            if client is not None:
                client.close()
    return 0 if success else 2


if __name__ == "__main__":
    raise SystemExit(main())
