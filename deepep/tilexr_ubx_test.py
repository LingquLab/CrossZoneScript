"""Check occupancy and physical NIC bindings before one native EP32 BS32 test."""
import concurrent.futures
import json
import pathlib
import tilexr_ubx_config as cfg
cfg.configure()
from common import HOSTS,scp
from tilexr_ubx_sync import tssh
def main():
    directory=pathlib.Path(__file__).parent
    def upload(item):
        i,host=item
        for name in ('tilexr_ubx_remote.py','tilexr_npu_status.py'):scp(host,directory/name,cfg.BASE+'/ops/'+name,'tilexr-test-'+name+'-'+host[-2:])
        path=cfg.ARTIFACTS/('node'+str(i)+'.json');path.write_text(json.dumps({'host_index':i,'coordinator':HOSTS[0],'port':48200}),encoding='utf-8')
        scp(host,path,cfg.BASE+'/node.json','tilexr-node-config-'+host[-2:])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(upload,enumerate(HOSTS)))
    for mode,timeout in [('preflight',220),('test',390)]:
        script='set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\nexec /usr/bin/python3 '+cfg.BASE+'/ops/tilexr_ubx_remote.py '+mode+'\n'
        tssh(script,'tilexr-'+mode+'-both',timeout)
if __name__=='__main__':main()
