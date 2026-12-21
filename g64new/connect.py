# Copyright (c) 2026 TileXR Project.
# 复用ModelArts技能端口发现实现，仅核对当前新作业八worker，不重复入口预检。
from pathlib import Path
import json,subprocess
from modelarts_workers import build_remote_script
root=Path.cwd();e=root/'g64new-evidence'
hosts=['10.129.108.205','10.129.108.56','10.129.107.117','10.129.109.53','10.129.110.87','10.129.105.175','10.129.108.215','10.129.109.194']
workers=[{'name':'worker-'+str(i),'ip':ip} for i,ip in enumerate(hosts)]
script=build_remote_script(workers,30000,30200,31000,None,None,'2ff29a5e-7b10-46f8-9268-ea46e153cbfd')
gateway=['ssh','-i',str(Path.home()/'Downloads/public_huabei3_fp8.pem'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=15','-p','30234','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
p=subprocess.run(gateway+['python3 -'],input=script.encode(),capture_output=True,timeout=200);(e/'connect.out').write_bytes(p.stdout);(e/'connect.err').write_bytes(p.stderr);assert p.returncode==0,'ModelArts connect failed'
text=p.stdout.decode(errors='replace');pos=text.find('{"entry');
# 技能末行输出单个完整JSON；入口banner保留在原始输出。
lines=text.splitlines();d=json.loads(lines[-1].removeprefix('__MA_JSON__'));(e/'workers.json').write_text(json.dumps(d,indent=2));print(json.dumps(d))
