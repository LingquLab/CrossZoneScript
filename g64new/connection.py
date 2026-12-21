# Copyright (c) 2026 TileXR Project.
# 只连接技能已核验的新作业动态端口，按实际Windows操作者隔离NFS与节点本地目录。
from pathlib import Path
import subprocess,shlex,json,os,re,datetime
root=Path.cwd();evidence=root/'g64new-evidence';info=json.loads((evidence/'workers.json').read_text());workers=info['workers'];assert info['all_ok'] and len(workers)==8 and info['ma_job_name']=='ma-job-2ff29a5e-7b10-46f8-9268-ea46e153cbfd'
hosts=[w['ssh_target'] for w in workers];ports=[int(w['ssh_port']) for w in workers];names=[w['hostname'] for w in workers]
operator=os.environ.get('USERNAME') or os.environ.get('USER');assert operator and re.fullmatch('[A-Za-z0-9_.-]+',operator)
job=info['ma_job_name'];base='/tmp/tilexr/'+operator+'/'+job
stamp=datetime.datetime.fromtimestamp(info['ma_job_start_time'],datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y%m%d_%H%M%S')
shared='/mnt/sfsturbo/tilexr/workspaces/'+operator+'/runs/'+stamp+'_'+job
key=Path.home()/'Downloads/public_huabei3_fp8.pem'
gateway=['ssh','-i',str(key),'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=15','-p','30234','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
def cloud(i,command,data=None,timeout=120):
 assert 0<=i<8
 remote=['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-p',str(ports[i]),'root@'+hosts[i],command]
 return subprocess.run(gateway+[shlex.join(remote)],input=data,capture_output=True,timeout=timeout)
