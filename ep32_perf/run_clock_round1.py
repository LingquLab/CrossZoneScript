"""One paired seed across O3, fusion, historical and latest RoCE; clock align enabled."""
import pathlib,json,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 import build_ubx_matrix as specs
 import test_o3_o4_fixes as compat
 base=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')
 original=json.loads((base/'ubx-matrix-build-v1/results.json').read_text());latest=json.loads((base/'roce730-clock-build-results.json').read_text())
 rows=[]
 for h in ['90.90.93.81','90.90.93.86']:
  for label,source in [('o3','o3'),('fusion','o5')]:
   row=next(x for x in original if x['label']==source and x['host']==h);rows.append(dict(label=label,host=h,result=row['result']))
  rows.append({'label':'roce433','host':h,'result':{'status':'VERIFIED_REUSE','root':'/root/deepep-build-validation/roce433-pair6473-v1','wheel_sha256':'6bd31766975ff46096d235fb0cdbcebf8cc8fce6f3c2ce85af7856d931138521' if h.endswith('.81') else '7bdbaf6020bfba4c7cf0fc274cee6e9bfecc276439284821360c33c3c20f602d'}})
  row=next(x for x in latest if x['host']==h);d=dict(row['result']);d['status']='VERIFIED_REUSE';rows.append({'label':'latest','host':h,'result':d})
 (base/'clock-round1-build-inputs.json').write_text(json.dumps(rows))
 specs.SPECS=[('roce433','433ecd2a25a34c82fd4f77668c4f722dace03cfe'),('o3','c75ae855dbb2673572a739ca61ee65b5e24d6bbb'),('fusion','be6ce6c41ef1bff5d8388cd0b6bbd5fae4ae6e11'),('latest','730b452583d9b6e7f4dc439323e8f2fc4f939087')]
 template.PREP=template.PREP.replace("package=pathlib.Path(d['python'])", "args+=['--clock-align','--clock-align-mode','stream']\npackage=pathlib.Path(d['python'])")
 headers={n:(HERE/'fusion_headers'/n).read_text() for n in ['ubx_dispatch.hpp','rdma_batch_encode.hpp']}
 fusion=compat.PATCH;a=fusion.index("p=pkg/'include/deep_ep/comm/rdma_batch_encode.hpp'");b=fusion.index("p=pkg/'include/deep_ep/comm/rdma_wire.hpp'")
 fusion=fusion[:a]+"(pkg/'include/deep_ep/impls/ep/ubx_dispatch.hpp').write_text(FUSION_HEADERS['ubx_dispatch.hpp'])\n(pkg/'include/deep_ep/comm/rdma_batch_encode.hpp').write_text(FUSION_HEADERS['rdma_batch_encode.hpp'])\n"+fusion[b:]
 template.PREP+='\nFUSION_HEADERS='+repr(headers)+'\n'
 for label,patch in [('o3',compat.PATCH),('fusion',fusion)]:
  template.PREP+='\nif '+repr('/clock-round1-'+label+'-')+' in ROOT:\n'+''.join(' '+line+'\n' for line in patch.splitlines())
 source=(HERE/'run_ubx_matrix.py').read_text().replace("base/'ubx-matrix-build-v1/results.json'","base/'clock-round1-build-inputs.json'").replace('assert len(rows)==16','assert len(rows)==8')
 source=source.replace("'FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS']","'FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS','ROCE433_CPU_BUILD_PASS','ROCE730_CPU_BUILD_PASS']")
 source=source.replace('ubx-matrix-run','clock-round1-run').replace("root='/root/deepep-test-validation/ubxmatrix-'","root='/root/deepep-test-validation/clock-round1-'")
 # Reuse the reversible MTU wrapper; only replace its inner matrix source.
 import diagnose_dcd_mtu as mtu
 wrapper=(HERE/'diagnose_dcd_mtu.py').read_text().replace('dcd-mtu-6473-once.json','clock-round1-mtu-once.json').replace('dcd-mtu-preparation.json','clock-round1-preparation.json').replace('dcd-mtu-restoration.json','clock-round1-restoration.json')
 a=wrapper.index("  source=(HERE/'run_ubx_matrix.py')");b=wrapper.index("  ns=",a)
 wrapper=wrapper[:a]+'  source=CLOCK_MATRIX_SOURCE\n'+wrapper[b:]
 ns={'__name__':'clock_round','__file__':str(HERE/'diagnose_dcd_mtu.py'),'CLOCK_MATRIX_SOURCE':source};exec(compile(wrapper,'clock-round.py','exec'),ns);ns['main']()
 result=json.loads((base/'clock-round1-run-status.json').read_text());out=[]
 for item in result['results']:
  posts=json.loads((pathlib.Path(item['archive'])/'post-results.json').read_text());cases=posts[0]['evidence'].get('results',[])
  out.append({'label':item['label'],'status':item['status'],'runtime_contended':item.get('runtime_contended'),'performance':item.get('performance'),'comparison':{k:cases[0].get('comparison',{}).get(k) for k in ['route_sha256','seed','clock_alignment_version','per_iteration_rank_alignment','per_iteration_device_alignment']} if cases else None})
 (base/'clock-round1-summary.json').write_text(json.dumps(out));print(json.dumps({'clock_aligned_round':1,'seed':20261128,'results':out}))

if __name__=='__main__':main()
