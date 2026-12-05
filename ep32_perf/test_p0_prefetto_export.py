import ast,copy
from pathlib import Path
source=Path(__file__).with_name('export_p0_prefetto_aiv_remote.py').read_text();tree=ast.parse(source);fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='convert')
namespace=dict(math=__import__('math'),LIMIT='unaligned fixture');exec(compile(ast.Module(body=[fn],type_ignores=[]),'<convert>','exec'),namespace)
report=dict(rank=3,frequency_hz=1e9,cores=[],records=[])
for i in range(56):
 start=10**12+i*10**9
 report['cores'].append(dict(core=i,role='sender' if i<24 else 'receiver_lower' if i<40 else 'receiver_upper',points=dict(kernel_entry=start,run_begin=start+10,before_finalize=start+1000,missing_point=0),receiver_counters=dict(tasks=i)))
 report['records'].append(dict(core=i,role=report['cores'][-1]['role'],stage='run',first_tick=start+10,last_tick=start+900,total_ticks=890))
events=namespace['convert'](report,0);stages=[e for e in events if e['ph']=='X'];assert len(stages)==56
assert all(e['ts']==0.01 and e['dur']==0.89 for e in stages)
assert len({e['tid'] for e in events if e.get('name')=='thread_name'})==56
assert not any(e.get('name')=='missing_point' for e in events)
shifted=copy.deepcopy(report)
for c in shifted['cores']:
 for name,value in c['points'].items():
  if value:c['points'][name]+=987654321
for r in shifted['records']:r['first_tick']+=987654321;r['last_tick']+=987654321
assert [(e['ts'],e['dur']) for e in namespace['convert'](shifted,0) if e['ph']=='X']==[(e['ts'],e['dur']) for e in stages]
bad=copy.deepcopy(report);bad['records'][0]['last_tick']=bad['records'][0]['first_tick']-1
try:namespace['convert'](bad,0)
except AssertionError:pass
else:raise AssertionError('Reject negative/corrupt stage')
print('CPU PASS: 56 AIV tracks, independent local origins despite raw offset, timestamp unit conversion, raw clock shifts invariant, zero points omitted, corrupt intervals rejected')
