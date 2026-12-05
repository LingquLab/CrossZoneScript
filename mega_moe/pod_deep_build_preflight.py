#!/usr/bin/env python3
"""只查询 Deep 测试所需的 Python、CANN 头文件和 C++ 编译能力，不启动 NPU。"""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_ep64_mte_read import connect_hosts
from pod_hccl_qualify import ENV


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    host_index = options.get("host_index", 0)
    assert isinstance(host_index, int) and 0 <= host_index < 8
    logging.disable(logging.CRITICAL)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    probe = r'''import importlib.util,json,os,subprocess
from pathlib import Path
sdk=Path(os.environ.get('ASCEND_HOME_PATH','/usr/local/Ascend/cann-9.2.0')).resolve()
names=('hccl_rank_graph.h','hcomm.h','hcomm_res.h','hcomm_channel.h','acl.h')
headers={name:next((str(p.relative_to(sdk)) for p in sdk.rglob(name)),None) for name in names}
files=list(sdk.rglob('acl_rt.h'))
api='\n'.join(p.read_text(errors='replace') for p in files)
candidates=[Path('/home/anaconda3/bin/python3'),Path('/usr/bin/python3'),Path('/usr/local/bin/python3')]
candidates+=list(Path('/home/anaconda3/envs').glob('*/bin/python3'))
py=[]
check="import importlib.util,importlib.metadata as m,json; out={};\nfor name,pkg in [('torch','torch'),('torch_npu','torch-npu')]:\n try: out[name]={'available':importlib.util.find_spec(name) is not None,'version':m.version(pkg)}\n except Exception as e: out[name]={'available':False,'error':type(e).__name__}\nprint(json.dumps(out))"
for path in dict.fromkeys(candidates):
 if not path.is_file(): continue
 try:
  p=subprocess.run([str(path),'-c',check],capture_output=True,text=True,timeout=15)
  py.append({'python':str(path),'exit_code':p.returncode,'packages':json.loads(p.stdout) if p.returncode==0 else {}})
 except Exception as e: py.append({'python':str(path),'error':type(e).__name__})
try:
 cxx=subprocess.run(['g++','-std=c++20','-fsyntax-only','-x','c++','-'],input='#include <format>\nint main(){auto s=std::format("{}",1);}\n',capture_output=True,text=True,timeout=20)
 format_ok=cxx.returncode==0
except Exception: format_ok=False
print(json.dumps({'host_index':host_index,'sdk':str(sdk),'headers':headers,'acl_binary_api':{name:name in api for name in ('aclrtBinaryLoadFromFile','aclrtBinaryGetFunction','aclrtLaunchKernelWithHostArgs')},'bisheng':(sdk/'bin/bisheng').is_file(),'cxx20_format':format_ok,'python':py,'npu_work_started':False}))
'''
    clients = {}
    try:
        client = connect_hosts(clients, (host_index,))[0]
        probe = f"host_index={host_index}\n" + probe
        command = ENV + "exec " + shlex.join(["timeout", "-k", "3", "100", "python3", "-c", probe])
        stdin, out, err = client.exec_command("bash -c " + shlex.quote(command), timeout=110)
        stdin.close()
        data, errors = out.read(), err.read()
        assert out.channel.recv_exit_status() == 0 and not errors
        print(json.dumps(json.loads(data)), flush=True)
    finally:
        for client in clients.values():
            client.close()


if __name__ == "__main__":
    main()
