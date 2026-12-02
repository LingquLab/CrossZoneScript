"""Private EP16 empty-dispatch timing; no correctness claim and no RDMA link."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent
EMPTY_PATCH=r'''
p=pkg/'include/deep_ep/impls/ep/dispatch.hpp'
t=p.read_text();start=t.index('__aicore__ inline void dispatch_body(');body=t.index('{',start)
t=t[:body+1]+'\n    return; // EMPTY_DISPATCH_TIMING_ONLY\n'+t[body+1:];p.write_text(t)
p=pkg/'backends/mesh_clos/elastic.py'
t=p.read_text();assert 'udma=not rdma,' in t;t=t.replace('udma=not rdma,','udma=False,').replace('use_1g_huge_pages=huge_pages,','use_1g_huge_pages=False,');p.write_text(t)
q=r/'launch.sh';q.write_text(q.read_text().replace('exec ', 'export DEEPEP_EMPTY_CLOCK_EP16=1\nexec ',1))
assert '--clock-align' in (r/'launch.sh').read_text(), 'Clock alignment missing from actual launcher'
(r/'empty-dispatch-contract.json').write_text(json.dumps({'measurement':'empty_dispatch_body','correctness':'intentionally_skipped','world_size':16,'clock_align':True,'launch_wrapper_retained':True}))
'''
def main():
 sys.path.insert(0,str(HERE))
 s=(HERE/'run_newpair_context.py').read_text()
 s=s.replace("HOSTS=['90.90.93.188','90.90.93.79']","HOSTS=['90.90.93.79']")
 s=s.replace("assert set(builds)==set(HOSTS)","builds={h:builds[h] for h in HOSTS};assert set(builds)==set(HOSTS)")
 s=s.replace("for variant in ['v0','v1','v2','v3']:","for variant in ['v0']:")
 s=s.replace("guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())","guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())\n template.PREP=template.PREP.replace(\"'--num-nodes','2'\",\"'--num-nodes','1'\").replace(\"'--dispatch-only'\",\"'--skip-check','--dispatch-only'\")")
 # Apply local test change after private package creation; omit any product-tree edit.
 needle="   def prepare(h):"
 assert needle in s
 s=s.replace(needle,"   prep_empty=prep+EMPTY_PATCH\n"+needle)
 s=s.replace("+prep,240)","+prep_empty,240)")
 s=s.replace("'90.90.93.188'","'90.90.93.79'")
 s=s.replace('/root/deepep-validation-6473-newpair-v1/env.sh','/usr/local/Ascend/cann-9.2.T101/set_env.sh')
 s=s.replace('len(guards)==2','len(guards)==1').replace("x.get('correctness')=='passed'","x.get('correctness')=='skipped'").replace("==32 for x in reports","==16 for x in reports")
 s=s.replace("'newpair-context-'","'empty-clock81-ep16-'").replace("'/context-'","'/empty-clock81-ep16-'")
 s=s.replace("'variant':variant,'status':", "'measurement':'empty_dispatch_body','correctness':'intentionally_skipped','world_size':16,'variant':variant,'status':")
 s=s.replace(" template.PREP=template.PREP.replace(", " template.PREP=template.PREP.replace(\"'--backend','rdma'\", \"'--backend','mte'\").replace(\"'DEEPEP_LL_BACKEND':'rdma'\", \"'DEEPEP_LL_BACKEND':'mte'\")\n template.PREP=template.PREP.replace(")
 receipt=__import__('json').loads(pathlib.Path('host81-empty-clock-build-receipt.json').read_text())
 assert receipt['revision']=='be6ce6c41ef1bff5d8388cd0b6bbd5fae4ae6e11' and receipt['status']=='EMPTY_CLOCK_CPU_BUILD_PASS'
 needle="builds={x['host']:x['result'] for x in json.loads(pathlib.Path('newpair-o5-build-results.json').read_text())}"
 assert needle in s
 s=s.replace(needle,"builds={'90.90.93.81':"+repr(receipt)+"}")
 s=s.replace('90.90.93.79','90.90.93.81').replace('NEWPAIR_O5_CPU_BUILD_PASS','EMPTY_CLOCK_CPU_BUILD_PASS').replace('cann-9.2.T101','cann-9.3.0').replace('/root/ep8flow/bin/python','/usr/bin/python3')
 s=s.replace("'--skip-check','--dispatch-only'", "'--skip-check','--clock-align','--clock-align-mode','stream','--dispatch-only'")
 ns={'__name__':'empty_dispatch_measurement','__file__':str(HERE/'run_newpair_context.py'),'EMPTY_PATCH':EMPTY_PATCH}
 exec(compile(s,'empty-dispatch-ep16.py','exec'),ns);ns['main']()
if __name__=='__main__':main()
