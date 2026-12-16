# Copyright (c) 2026 TileXR Project.
# 查询可用文件系统并检查固定 Git 代码通路，不执行硬件测试。
from pathlib import Path
import json,subprocess,concurrent.futures
from remote_preflight import ns,root
commands=[
"findmnt -rn -o TARGET,FSTYPE | head -35; ls -ld /root/huabei3-alltoall-32p-55c9329a /home/ma-user /mnt /cache /data /root 2>/dev/null; df -h /root; timeout 20 git ls-remote https://github.com/LingquLab/TileXR.git refs/heads/perf/grouped-clock 2>/dev/null",
"findmnt -rn -o TARGET,FSTYPE | head -20; df -h /root"
]
rows=[]
for i in range(4):
 p=ns['cloud'](i,commands[0 if i==0 else 1],capture_output=True,timeout=40)
 rows.append({'node':i,'code':p.returncode,'out':p.stdout.decode(errors='replace')[-5000:]})
p=subprocess.run(['git','ls-remote','https://github.com/LingquLab/TileXR.git','refs/heads/perf/grouped-clock'],capture_output=True,timeout=30)
rows.append({'green_git':p.returncode,'out':p.stdout.decode(errors='replace')[:150]})
print(json.dumps(rows))
