# Copyright (c) 2026 TileXR Project.
# 仅通过已授权ModelArts入口访问本作业八节点，连接材料只引用文件路径。
from pathlib import Path
import subprocess,shlex
root=Path.cwd();evidence=root/'g6421-evidence';evidence.mkdir(exist_ok=True)
hosts=['10.129.108.69','10.129.107.123','10.129.109.128','10.129.108.110','10.129.107.235','10.129.111.157','10.129.106.159','10.129.105.195']
key=Path.home()/'Downloads/public_huabei3_fp8.pem'
known_hosts=evidence/'known-hosts-6f24fc4a'
gateway=['ssh','-o','UserKnownHostsFile='+str(known_hosts),'-i',str(key),'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=15','-p','32338','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
def cloud(i,command,data=None,timeout=120):
 assert 0<=i<8
 remote=['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-p',str(ports[i]),'root@'+hosts[i],command]
 return subprocess.run(gateway+[shlex.join(remote)],input=data,capture_output=True,timeout=timeout)

base='/cache/grouped64-d6ed91a6-6f24fc4a'
ports=[30074,30075,30076,30077,30078,30079,30080,30083]
names=['hyperinstance-ktsmq-%05d'%i for i in [4,2,5,8,6,1,7,3]]
