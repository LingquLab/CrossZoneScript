import json,logging,shlex
from concurrent.futures import ThreadPoolExecutor
from run_pod94_99 import parse_9499_hosts,ctr_exec,PYTHON_BIN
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
 rc,out,err=ctr_exec(h,u,pw,'source /usr/local/Ascend/cann-9.3.0/set_env.sh && '+shlex.join([PYTHON_BIN,'-c',code]),timeout=30)
 return {'host':h,'rc':rc,'dependencies':json.loads(out) if rc==0 else {}}
with ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(one,entries))
print(json.dumps({'hosts':rows}))
assert all(r['rc']==0 for r in rows)
