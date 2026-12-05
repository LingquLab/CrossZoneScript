#!/usr/bin/env python3
"""核对 CANN 9.2 的 Hcomm 头文件兼容位置及 C++20 编译器，不使用 NPU。"""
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
    opts = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    index = opts.get("host_index", 4)
    assert isinstance(index, int) and 0 <= index < 8
    logging.disable(logging.CRITICAL)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    probe = r'''import json,os,re,shutil,subprocess
from pathlib import Path
sdk=Path(os.environ.get('ASCEND_HOME_PATH','/usr/local/Ascend/cann-9.2.0')).resolve()
include=sdk/'aarch64-linux/include'
header_paths={name:(include/name).is_file() for name in ('hcomm/hcomm_channel.h','hccl/hcomm_channel.h','hcomm/hcomm_res.h')}
symbols={name:[] for name in ('HcommEndpointCreate','HcommChannelCreate','HcommMemReg','HcommMemUnreg','HcommChannelGetStatus')}
for name in ('hcomm_channel.h','hcomm_res.h'):
 for path in sdk.rglob(name):
  text=path.read_text(errors='replace')
  for symbol in symbols:
   if re.search(r'\b'+symbol+r'\s*\(',text): symbols[symbol].append(str(path.relative_to(sdk)))
candidates=[shutil.which(name) for name in ('g++','g++-15','g++-14','g++-13','g++-12','aarch64-conda-linux-gnu-c++')]
for folder in (Path('/home/anaconda3/envs/dsv4_bf16/bin'),Path('/home/anaconda3/envs/megamoe_zyx/bin'),Path('/usr/local/gcc/bin'),Path('/usr/local/gcc13/bin'),Path('/opt/rh/gcc-toolset-13/root/usr/bin')):
 candidates += [str(p) for p in folder.glob('*g++')]+[str(p) for p in folder.glob('*c++')]
rows=[]
for path in dict.fromkeys(p for p in candidates if p and Path(p).is_file()):
 try:
  result=subprocess.run([path,'-std=c++20','-fsyntax-only','-x','c++','-'],input='#include <format>\nint main(){auto s=std::format("{}",1);}\n',text=True,capture_output=True,timeout=15)
  rows.append({'compiler':path,'format_ok':result.returncode==0})
 except Exception as e: rows.append({'compiler':path,'error':type(e).__name__})
source='#include <hccl/hccl.h>\n#include <hcomm/hcomm_res.h>\n#include <hccl/hcomm_channel.h>\nint main(){ (void)&HcommEndpointCreate; (void)&HcommChannelCreate; (void)&HcommMemReg; (void)&HcommMemUnreg; (void)&HcommChannelGetStatus;}\n'
p=subprocess.run(['g++','-std=c++17','-fsyntax-only','-x','c++','-', '-I'+str(include),'-I'+str(sdk/'aarch64-linux/pkg_inc')],input=source,text=True,capture_output=True,timeout=30)
print(json.dumps({'host_index':host_index,'header_paths':header_paths,'symbols':symbols,'compilers':rows,'api_compile_exit':p.returncode,'api_compile_errors':[x[:350] for x in p.stderr.splitlines() if 'error:' in x][:5],'npu_work_started':False}))
'''
    clients = {}
    try:
        client = connect_hosts(clients, (index,))[0]
        probe = f"host_index={index}\n" + probe
        command = ENV + "exec " + shlex.join(["timeout", "-k", "3", "100", "python3", "-c", probe])
        stdin, out, err = client.exec_command("bash -c " + shlex.quote(command), timeout=110)
        stdin.close()
        data, errors = out.read(), err.read()
        assert out.channel.recv_exit_status() == 0 and not errors
        print(json.dumps(json.loads(data)), flush=True)
    finally:
        for client in clients.values(): client.close()


if __name__ == "__main__": main()
