import json,logging,shlex
from concurrent.futures import ThreadPoolExecutor
from run_pod94_99 import parse_9499_hosts,ssh_connect_host,PYTHON_BIN,CONTAINER_NAME
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts()
code=r'''
import importlib.util,pathlib,json
root=pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/src/candidate/.megamoe-runs/code')
a=[p for p in root.glob('25cd25c5044393bae81dcf0d4c4457bfb4b12a88-*') if p.is_dir()]
mods={}
for m in ('torch','torch_npu','deep_ep','tilelang'):
 try: mods[m]=importlib.util.find_spec(m) is not None
 except Exception as e: mods[m]=type(e).__name__
print(json.dumps({'modules':mods,'snapshot_count':len(a),'reference_source_present':bool(a and (a[0]/'third-party/tilelang_ops/swiglu_apply_weight_to_fp8.py').is_file()),'pythonpath_candidates':[str(p) for pattern in ('/mnt/share/megamoe_ep64_v10/src/*/third-party/*','/opt/*deep*','/workspace/*deep*') for p in pathlib.Path('/').glob(pattern.lstrip('/'))][:12]}))
'''
def one(item):
 h,pw=item
 try:
  with ssh_connect_host(h,u,pw,attempts=1) as client:
   cmd=shlex.join(['docker','exec',CONTAINER_NAME,'bash','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh && '+shlex.join([PYTHON_BIN,'-c',code])])
   stdin,out,err=client.exec_command(cmd,timeout=30)
   stdin.close(); stdout=out.read(12000).decode('utf-8','replace'); stderr=err.read(2000).decode('utf-8','replace'); rc=out.channel.recv_exit_status()
   return {'host':h,'ssh':'AUTHENTICATED','rc':rc,'dependencies':json.loads(stdout.strip().splitlines()[-1]) if rc==0 else {},'error_excerpt':stderr[-400:] if rc else ''}
 except Exception as exc:
  return {'host':h,'query':'UNAVAILABLE','error_type':type(exc).__name__}

with ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(one,entries))
print(json.dumps({'hosts':rows}))
# Query completion does not imply all hosts or reference dependencies are available.
