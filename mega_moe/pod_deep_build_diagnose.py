#!/usr/bin/env python3
"""只读提取固定 Deep 构建的首批编译错误和候选函数类型说明。"""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex
import sys
from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    revision = options["revision"]
    assert re.fullmatch(r"[0-9a-f]{40}", revision)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    probe = r'''import json,re
from pathlib import Path
root=Path(remote)
paths=[root/'build/device-build.log',root/'build.log']
out=[]
for path in paths:
 if path.exists():
  lines=path.read_text(errors='replace').splitlines()
  first=next((i for i,line in enumerate(lines) if 'error:' in line),len(lines))
  out.append({'log':path.name,'compiler_messages':[x[:600] for x in lines[first:] if re.search(r'error:|note:',x)][:8]})
print(json.dumps({'revision':revision,'logs':out}))
'''
    connected = {}
    try:
        client = connect_hosts(connected, (4,))[0]
        script = "remote=" + repr("/tmp/mega-moe-ceab9981-deep-tilexr-" + revision[:8]) + "\nrevision=" + repr(revision) + "\n" + probe
        stdin, out, err = client.exec_command(shlex.join(["python3", "-c", script]), timeout=30)
        stdin.close()
        raw, errors = out.read(), err.read()
        assert out.channel.recv_exit_status() == 0 and not errors
        print(json.dumps(json.loads(raw)), flush=True)
    finally:
        for client in connected.values(): client.close()


if __name__ == "__main__": main()
