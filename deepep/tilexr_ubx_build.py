"""Build the pinned runtime and Dispatch on both servers through tssh."""
import concurrent.futures
import pathlib
import tilexr_ubx_config as cfg
cfg.configure()
from common import HOSTS,scp
from tilexr_ubx_sync import tssh

def main():
    def upload(host):scp(host,pathlib.Path(__file__).with_name('tilexr_ubx_remote.py'),cfg.BASE+'/ops/tilexr_ubx_remote.py','tilexr-build-helper-'+host[-2:])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(upload,HOSTS))
    script='set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\nexec /usr/bin/python3 '+cfg.BASE+'/ops/tilexr_ubx_remote.py build\n'
    tssh(script,'tilexr-build-both',2900)

if __name__=='__main__':main()
