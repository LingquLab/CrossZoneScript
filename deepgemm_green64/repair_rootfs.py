"""从原镜像修复共享rootfs，核验后仅重启本轮57节点的空闲容器。"""
import argparse,json,pathlib
from session_ssh import SessionSSH
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--args-file',required=True,help='Bridge参数文件；本任务不接受额外开关')
a=p.parse_args()
args=json.loads(pathlib.Path(a.args_file).read_text(encoding='utf-8'))
assert not args,'unexpected_repair_arguments'
folder=pathlib.Path(__file__).parent
source=(folder/'repair_rootfs_remote.py').read_text(encoding='utf-8')+'\n'+(folder/'activate_repaired_rootfs.py').read_text(encoding='utf-8')
compile(source,'remote-rootfs-repair','exec')
with SessionSSH(pathlib.Path(a.args_file).parent/'ssh-logs') as ssh:
    result=ssh.run('7.248.102.57',source,'repair-rootfs',timeout=3300)
assert result.get('status')=='PASS',result
print(json.dumps(dict(rootfs_repair=result,npu_workloads_started=False)))
