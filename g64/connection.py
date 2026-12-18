# Copyright (c) 2026 TileXR Project.
# 仅通过已授权ModelArts入口访问本作业八节点，连接材料只引用文件路径。
from pathlib import Path
import subprocess,shlex
root=Path.cwd();evidence=root/'g64-evidence';evidence.mkdir(exist_ok=True)
hosts=['12.16.6.101','12.16.20.82','12.16.55.36','12.16.41.249','12.16.17.85','12.16.63.22','12.16.21.180','12.16.59.95']
key=Path.home()/'Downloads/public_huabei3_fp8.pem'
gateway=['ssh','-i',str(key),'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=15','-p','31146','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
def cloud(i,command,data=None,timeout=120):
 assert 0<=i<8
 remote=['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-p','2222','root@'+hosts[i],command]
 return subprocess.run(gateway+[shlex.join(remote)],input=data,capture_output=True,timeout=timeout)

base='/cache/grouped64-d6ed91a6-45a9b077'
